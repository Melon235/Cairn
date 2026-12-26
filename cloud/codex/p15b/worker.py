"""Disconnected coordinator. Only synthetic trees, test DB and an IPC grant enter here."""

import os
import socket
import subprocess
import sys
from pathlib import Path

from cloud.codex.p15 import identity, session
from evaluation.development.flash.construction.trial import host, runner
from evaluation.development.flash.construction.trial.base import digest, tree_hash
from evaluation.development.flash.construction.trial.judge import judge
from evaluation.development.flash.construction.trial.ledger import require

from .common import ROOT, receive, save, send


def main():
    require(
        not {"DEEPSEEK_API_KEY", "OPENAI_API_KEY", "HTTPS_PROXY", "DSH_HOME", "NODE_OPTIONS"}
        & os.environ.keys()
        and not identity.ROOT.exists()
        and not Path("/run/docker.sock").exists()
        and {i for _, i in socket.if_nameindex()} == {"lo"},
        "Isolation",
    )
    args = receive()
    port = args["port"]
    require(type(port) is int and 0 < port < 65536, "Bad port")
    pg = subprocess.Popen(
        [
            "/usr/bin/systemd-socket-activate",
            f"--listen=127.0.0.1:{port}",
            "/usr/lib/systemd/systemd-socket-proxyd",
            "/ipc/pg.sock",
        ],
        env={},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        os.environ["CAIRN_DSN"] = (
            f"postgresql://postgres:{args['password']}@127.0.0.1:{port}/cairn_flash"
        )
        subprocess.run(
            [sys.executable, "-IB", ROOT / "cloud/codex/smoke.py", "--cloud"],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            timeout=30,
        )
        dsh = Path(os.environ["CAIRN_DSH_TEST_BIN"])
        chains = runner.chains()
        send("READY")
        while True:
            job = receive()
            if job == "finish":
                send("CLOSED")
                return
            slot = job["slot"]
            feature, stage, arm = slot["feature"], slot["stage"], slot["arm"]
            snapshots = chains[feature, arm]
            prior = snapshots[-1]
            require(
                len(snapshots) == stage and tree_hash(prior) == job["before"], "Broken lineage"
            )
            project = (
                "yard"
                + digest(
                    [job["contract"], "pair" if arm != "N" and stage == 1 else arm.lower()]
                )[:16]
            )
            seed = Path("/run") / project
            folder = Path("/run") / digest(job["name"])[:16]
            reused = (seed / "index.json").exists()
            prepared = host.prepare(
                seed, folder, slot, snapshots, project, dsh, folder / "relay.yaml"
            )
            send("PREPARED")
            grant = receive()
            lease = grant["lease"]
            require(
                lease["slot"] == job["name"]
                and lease["contract"] == job["contract"]
                and lease["transport"] == "official",
                "Wrong position",
            )
            path = folder / "lease.json"
            save(path, lease)
            prepared[-1].update(channel="/ipc/messages", grant=grant["reference"])
            after, raw = session.launch(
                prepared, folder, dsh, prior, path, frozen=job["registration"]
            )
            raw.update(seed_reused=reused, prior=tree_hash(prior))
            send(raw)
            result = receive()
            if result == "lost":
                require(prior == after, "Lost request edited the tree")
                send(dict(patch=None, grade=None))
            else:
                require(result == "grade", "Not settled")
                grade = judge(prior, after, feature, stage, runner.finished(raw))
                patch = {p: after[p].decode() for p in grade["edits"]}
                snapshots.append(after)
                send(dict(patch=patch, grade=grade))
    finally:
        pg.terminate()
        pg.wait(timeout=10)


if __name__ == "__main__":
    os.umask(0o077)
    main()
