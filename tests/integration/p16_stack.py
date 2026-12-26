"""Disposable PostgreSQL supervisor and disconnected dsh worker for the 72-slot stress test."""

import os
import socket
import subprocess
import sys
import tempfile
import traceback
from contextlib import contextmanager
from pathlib import Path

from cloud.codex.p15 import gate, identity
from cloud.codex.p15b import isolate
from cloud.codex.p15b.common import PATH, ROOT, receive, send
from cloud.codex.p16 import worker
from cloud.codex.p16.events import WorkerFailure, reason
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import digest
from evaluation.development.flash.construction.trial.ledger import require


def command(role, ipc):
    cmd = isolate.sandbox("worker", ipc)
    if role == "sessions":
        # The server socket and the message socket have different lifetimes.
        i = cmd.index("--remount-ro")
        cmd[i:i] = ["--ro-bind", "/ipc/pg.sock", "/pg.sock"]
    return [*cmd[:-1], "tests.integration.p16_stack", role]


def supervisor():
    """The only host operation is the existing loopback-only, tmpfs-backed test DB."""
    with tempfile.TemporaryDirectory() as tmp:
        ipc = Path(tmp)
        with isolate.database(ipc) as connection:
            with subprocess.Popen(
                command("controller", ipc),
                env={"PATH": PATH},
                stdin=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            ) as child:
                send(connection, child.stdin)
                child.stdin.close()
                require(child.wait() == 0, "Stress failed")
    print("CLEAN", flush=True)


def session(job):
    slot, lease = job["slot"], job["lease"]
    require(
        job["action"] == "session"
        and lease["transport"] == "loopback"
        and ledger.SCHEDULE[lease["position"] - 1] == slot
        and lease["slot"] in {ledger.name(slot), ledger.name(slot) + "-retry"},
        "Wrong session",
    )
    arm = slot["arm"]
    group = "pair" if arm != "N" and slot["stage"] == 1 else arm.lower()
    seed = Path("/run") / ("yard" + digest([lease["contract"], group])[:16])
    with tempfile.TemporaryDirectory(dir="/run") as tmp:
        return worker.evaluate(job, seed=seed, folder=Path(tmp) / "task")


def sessions():
    connection = receive()
    port = connection["port"]
    require(ledger.integer(port, 1) and port <= 65535, "Invalid local port")
    with subprocess.Popen(
        [
            "/usr/bin/systemd-socket-activate",
            f"--listen=127.0.0.1:{port}",
            "/usr/lib/systemd/systemd-socket-proxyd",
            "/pg.sock",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={},
    ) as relay:
        try:
            os.environ["CAIRN_DSN"] = (
                f"postgresql://postgres:{connection['password']}@127.0.0.1:{port}/cairn_flash"
            )
            subprocess.run(
                [sys.executable, "-IB", ROOT / "cloud/codex/smoke.py", "--cloud"],
                check=True,
                timeout=30,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            send("READY")
            while (job := receive()) != "finish":
                send(session(job))
            send("CLOSED")
        finally:
            relay.terminate()
            relay.wait(timeout=10)


@contextmanager
def coordinator(connection):
    with tempfile.TemporaryDirectory() as tmp:
        ipc = Path(tmp)
        with isolate.child(command("sessions", ipc)) as child:
            send(connection, child.stdin)
            require(receive(child.stdout) == "READY", "No isolated worker")

            def run(relay, chain):
                require(type(relay.transport) is gate.Loopback, "Local only")
                with gate.channel(relay, ipc / "messages"):
                    send(
                        dict(
                            action="session",
                            slot=relay.slot,
                            lease=relay.lease,
                            snapshots=[{k: v.decode() for k, v in t.items()} for t in chain],
                            port=relay.transport.port,
                            grant=digest(relay.grant),
                        ),
                        child.stdin,
                    )
                    with relay.trace.at("receive"):
                        result = receive(child.stdout)
                        if "failure" in result:
                            raise WorkerFailure(result["failure"])
                return chain[-1] | {k: v.encode() for k, v in result["patch"].items()}, result[
                    "raw"
                ]

            yield run
            send("finish", child.stdin)
            require(receive(child.stdout) == "CLOSED", "Unclosed worker")


def main(role):
    require(
        __debug__
        and not identity.ROOT.exists()
        and not {
            "DEEPSEEK_API_KEY",
            "OPENAI_API_KEY",
            "CAIRN_DSN",
            "HTTPS_PROXY",
            "GITHUB_ACTIONS",
        }
        & os.environ.keys(),
        "Unexpected environment",
    )
    if role == "supervisor":
        supervisor()
        return
    require(
        not Path("/run/docker.sock").exists()
        and {n for _, n in socket.if_nameindex()} == {"lo"},
        "Isolation",
    )
    if role == "sessions":
        sessions()
    elif role == "controller":
        from .p16_stress import stress

        with coordinator(receive()) as run:
            stress(run)
    else:
        raise ValueError("Unknown role")


if __name__ == "__main__":
    os.umask(0o077)
    role = sys.argv[1]
    try:
        main(role)
    except Exception as exc:
        for frame, line in traceback.walk_tb(exc.__traceback__):
            name = Path(frame.f_code.co_filename).name
            if name in {
                "p16_stack.py",
                "p16_stress.py",
                "recovery.py",
                "history.py",
                "worker.py",
                "gate.py",
                "ledger.py",
            }:
                print(
                    "FAULT",
                    name,
                    line,
                    reason(exc),
                    file=sys.stderr if role == "sessions" else sys.stdout,
                    flush=True,
                )
        if role == "sessions":
            send(dict(failure=reason(exc)))
        else:
            print("STOP", reason(exc), flush=True)
        raise SystemExit(1) from None
