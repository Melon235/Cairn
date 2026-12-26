"""Ephemeral Docker PostgreSQL + otherwise disconnected, credential-free worker."""

import re
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from cloud.codex.p15.registration import HOST, checksum
from evaluation.development.flash.construction.trial.ledger import require

from .common import PATH, ROOT, receive, send

IMAGE = "postgres:17.8-alpine"
DOCKER = ["/usr/local/bin/docker", "--host=unix:///var/run/docker.sock"]
BOX = HOST / "bwrap"
HOME = HOST / "home"
CACHE = HOME / ".cache/cairn-codex"


def docker(*args, **env):
    return subprocess.check_output(
        [*DOCKER, *args],
        env=dict(PATH=PATH, HOME="/tmp", **env),
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=45,
        text=True,
    ).strip()


def sandbox(module, ipc=None):
    lock = checksum(ROOT / "cloud/codex/package-lock.json")
    dsh = CACHE / lock / "node_modules/.bin/dsh"
    cmd = [
        str(BOX),
        "--unshare-user",
        "--unshare-pid",
        "--unshare-net",
        "--unshare-ipc",
        "--unshare-uts",
        "--die-with-parent",
        "--cap-drop",
        "ALL",
    ]
    for p in (
        "/usr",
        "/etc/passwd",
        "/etc/group",
        "/etc/nsswitch.conf",
        "/etc/hosts",
        str(CACHE),
        str(HOME / ".local/share/uv/python"),
        str(ROOT),
        str(BOX),
        "/opt/codex/runtimes/codex-primary-runtime/dependencies/python",
        "/opt/codex/runtimes/codex-primary-runtime/dependencies/node",
    ):
        cmd += ["--ro-bind", p, p]
    cmd += [
        "--ro-bind",
        str(BOX),
        "/usr/bin/bwrap",
        "--symlink",
        "usr/bin",
        "/bin",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--tmpfs",
        "/run",
    ]
    if ipc is not None:
        cmd += ["--ro-bind", str(ipc), "/ipc"]
    cmd += ["--remount-ro", "/", "--chdir", str(ROOT), "--clearenv"]
    for name, value in dict(
        LANG="C.UTF-8",
        PATH=PATH,
        HOME="/tmp",
        TMPDIR="/run",
        CAIRN_DSH_TEST_BIN=dsh,
        CAIRN_BWRAP=BOX,
        PYTHONDONTWRITEBYTECODE="1",
    ).items():
        cmd += ["--setenv", name, str(value)]
    return [*cmd, "--", sys.executable, "-B", "-m", "cloud.codex.p15b." + module]


@contextmanager
def child(cmd):
    with subprocess.Popen(
        cmd,
        env={"PATH": PATH},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as p:
        try:
            yield p
            p.stdin.close()
            require(p.wait(timeout=30) == 0, "Isolated process failed")
        finally:
            if p.poll() is None:
                p.kill()


@contextmanager
def database(ipc):
    password = secrets.token_hex(24)
    tag = "org.cairn.test=p15-" + secrets.token_hex(10)
    name = "yard-" + secrets.token_hex(10)
    try:
        cid = docker(
            "run",
            "--name",
            name,
            "--rm",
            "--detach",
            "--pull=never",
            "--label",
            tag,
            "--tmpfs",
            "/var/lib/postgresql/data",
            "--publish",
            "127.0.0.1::5432",
            "--env",
            "POSTGRES_DB=cairn_flash",
            "--env",
            "POSTGRES_PASSWORD",
            IMAGE,
            POSTGRES_PASSWORD=password,
        )
        require(re.fullmatch("[0-9a-f]{64}", cid), "Unexpected Docker result")
        address = docker("port", cid, "5432/tcp")
        require(re.fullmatch(r"127\.0\.0\.1:\d+", address), "Unexpected DB address")
        for _ in range(60):
            try:
                docker(
                    "exec",
                    cid,
                    "pg_isready",
                    "-q",
                    "-h",
                    "127.0.0.1",
                    "-U",
                    "postgres",
                    "-d",
                    "cairn_flash",
                )
                break
            except subprocess.CalledProcessError:
                time.sleep(1)
        else:
            raise RuntimeError("Temporary database failed")
        path = ipc / "pg.sock"
        with subprocess.Popen(
            [
                "/usr/bin/systemd-socket-activate",
                "--listen=" + str(path),
                "/usr/lib/systemd/systemd-socket-proxyd",
                address,
            ],
            env={},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as relay:
            try:
                for _ in range(100):
                    if path.is_socket():
                        break
                    time.sleep(0.05)
                require(path.is_socket(), "No DB bridge")
                yield dict(port=int(address.rsplit(":", 1)[1]), password=password)
            finally:
                relay.terminate()
                relay.wait(timeout=10)
    finally:
        ids = docker("ps", "-aq", "--no-trunc", "--filter", "label=" + tag).split()
        for c in ids:
            require(
                docker("inspect", "-f", "{{.Name}}", c) == "/" + name, "Unrelated container"
            )
            docker("stop", "--time", "10", c)
        for _ in range(50):
            if not docker("ps", "-aq", "--filter", "label=" + tag):
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("Cleanup unconfirmed")


@contextmanager
def coordinator():
    with tempfile.TemporaryDirectory(prefix="p15-") as directory:
        ipc = Path(directory)
        with database(ipc) as connection, child(sandbox("worker", ipc)) as p:
            send(connection, p.stdin)
            require(receive(p.stdout) == "READY", "No isolated worker")
            yield ipc, p
            send("finish", p.stdin)
            require(receive(p.stdout) == "CLOSED", "Worker not closed")
