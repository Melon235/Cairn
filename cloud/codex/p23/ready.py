"""Real disposable Docker start barriers. No external network, published port or data."""

import os
import re
import secrets
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from cloud.codex.p15b import isolate
from cloud.codex.p21.core import digest, directory, exact, load, need, save

from . import common, counter

IMAGE = "sha256:86b2714af70f2db20155c8111faf54dcd64010136c1320fa2fc7243ba1b0154c"
BARRIER = "while [ ! -f /tmp/approved ]; do sleep 0.1; done; exec /usr/local/bin/docker-entrypoint.sh postgres"


def ready(cid):
    try:
        isolate.docker(
            "exec",
            cid,
            "pg_isready",
            "-q",
            "-h",
            "127.0.0.1",
            "-U",
            "postgres",
            "-d",
            "scratch",
        )
    except subprocess.CalledProcessError as exc:
        need(exc.returncode in (1, 2), "READINESS")
        return False
    return True


@contextmanager
def cluster():
    label = "org.cairn.test=p23-" + secrets.token_hex(12)
    name = "p23-ready-" + secrets.token_hex(12)

    def owned():
        return isolate.docker("ps", "-aq", "--no-trunc", "--filter", "label=" + label).split()

    try:
        cid = isolate.docker(
            "run",
            "--rm",
            "--name",
            name,
            "--label",
            label,
            "--pull=never",
            "--detach",
            "--network=none",
            "--log-driver=none",
            "--tmpfs",
            "/var/lib/postgresql/data",
            "--tmpfs",
            "/tmp",
            "--env",
            "POSTGRES_DB=scratch",
            "--env",
            "POSTGRES_PASSWORD",
            "--entrypoint",
            "/bin/sh",
            isolate.IMAGE,
            "-eu",
            "-c",
            BARRIER,
            POSTGRES_PASSWORD=secrets.token_hex(24),
        )
        need(re.fullmatch("[0-9a-f]{64}", cid))
        exact(owned(), [cid])
        exact(
            isolate.docker(
                "inspect",
                "--format",
                "{{.Image}} {{.HostConfig.NetworkMode}} {{.State.Running}}",
                cid,
            ),
            IMAGE + " none true",
        )
        exact(isolate.docker("port", cid), "")
        yield cid
    finally:
        for current in owned():
            exact(isolate.docker("inspect", "--format", "{{.Name}}", current), "/" + name)
            isolate.docker("stop", "--time", "5", current)
        for _ in range(50):
            if not owned():
                break
            time.sleep(0.1)
        need(not owned(), "OWNED_CLEANUP")


def barrier(base, confirmed):
    # Provisioning can only cross from blocked to ready. An existing intent
    # irrevocably spends this isolated fixture, just as in the trial.
    need(confirmed is True, "NOT_READY")
    claim = dict(fixture="no-client", reserve=counter.guard("practice", 0, 0))
    save(base / "once", claim)
    return claim


def run(base):
    directory(base)
    need(not list(base.iterdir()), "SPENT")
    exact(isolate.docker("image", "inspect", isolate.IMAGE, "--format", "{{.Id}}"), IMAGE)
    for release in (False, True):
        with cluster() as cid:
            try:
                barrier(base, ready(cid))
            except common.Stop as exc:
                exact(str(exc), "NOT_READY")
            else:
                need(False, "BYPASS")
            need(not list(base.iterdir()), "EARLY_OPEN")
            if release:
                isolate.docker("exec", cid, "touch", "/tmp/approved")
                for _ in range(80):
                    if ready(cid):
                        break
                    time.sleep(0.25)
                sql = isolate.docker(
                    "exec",
                    cid,
                    "psql",
                    "-XAt",
                    "-U",
                    "postgres",
                    "-d",
                    "scratch",
                    "-c",
                    "SELECT current_setting('server_version_num'),count(*) FROM pg_stat_user_tables",
                )
                exact(sql, "170008|0")
                opened = barrier(base, ready(cid))
                try:
                    barrier(base, True)
                except FileExistsError:
                    exact(load(base / "once", private=True), opened)
                else:
                    need(False, "REOPEN")
        print("READY_CHECK", int(release), "CLEAN", flush=True)
    note = common.attested(
        "readiness",
        dict(
            image=IMAGE,
            blocked=2,
            created=2,
            aborted=1,
            ready=1,
            openings=1,
            rejected=1,
            cleaned=2,
            published_ports=0,
            provider=0,
            script=common.fingerprint(["ready.py", "ready.sh"]),
        ),
    )
    save(base / "receipt", note)
    print("READINESS", digest(note), flush=True)


if __name__ == "__main__":
    exact(sys.argv[1:], ["check"])
    need(
        os.geteuid() != 0
        and not {"GITHUB_ACTIONS", "DEEPSEEK_API_KEY", "HTTP_PROXY", "DOCKER_HOST"}
        & os.environ.keys()
    )
    need(Path("/var/run/docker.sock").is_socket())
    common.run(lambda: run(common.BASE / "D/readiness"))
