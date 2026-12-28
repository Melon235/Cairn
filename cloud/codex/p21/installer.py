"""Installed worker with a disposable database. Only the parent process sees Docker."""

import os
import re
import select
import socket
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from cloud.codex.p15b import isolate
from cloud.codex.p15b.common import PATH, ROOT, receive, send
from cloud.codex.p20.recovery import artifacts, package

from . import hub
from .core import disconnected, exact, load, need

ROLES = ("readers", "delivery")
WORK = Path("/tmp/build-cairn")


def mounts(ipc, role):
    need(role in ROLES)
    cmd = isolate.sandbox("worker", ipc)
    pos = cmd.index("--remount-ro")
    for src, target in ((package.CACHE / "uv", package.CACHE / "uv"), ("/ops", "/ops")):
        cmd[pos:pos] = ["--ro-bind", str(src), str(target)]
    return [*cmd[:-1], "cloud.codex.p21.installer", role]


def new_install():
    """Reproduce the complete product before adding separately locked test tooling."""
    WORK.mkdir(mode=0o700)
    libs, wheel = package.install(WORK)
    actual = artifacts.files(WORK / "venv")
    official = load(ROOT / "cloud/codex/p20/rehearsal.json")["memory"]
    exact(
        [artifacts.content(wheel), actual["sha256"], actual["entries"]],
        [official["wheel"], official["environment"], official["installed_entries"]],
        "PRODUCT_IMAGE",
    )
    dest = WORK / "venv"
    subprocess.run(
        [
            package.UV,
            "--no-config",
            "sync",
            "--frozen",
            "--no-install-project",
            "--inexact",
            "--python",
            sys.executable,
        ],
        cwd=WORK / "source",
        env={
            "HOME": str(WORK),
            "UV_OFFLINE": "1",
            "UV_CACHE_DIR": str(WORK / "cache"),
            "UV_PYTHON_DOWNLOADS": "never",
            "UV_LINK_MODE": "copy",
            "PATH": "/usr/bin:/bin",
            "UV_PROJECT_ENVIRONMENT": str(dest),
            "LANG": "C.UTF-8",
            "SOURCE_DATE_EPOCH": "1700000000",
        },
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=240,
        check=True,
    )
    package.installed_receipt(wheel, dest, libs)
    after = artifacts.files(dest)
    return dest / "bin/python", dict(
        product=actual["sha256"],
        wheel=artifacts.content(wheel),
        tests=after["sha256"],
        files=after["entries"],
    )


def client_sandbox(role):
    # The driver already has its own namespace. The client gets another one,
    # with its own loopback and a read-only mount of the complete installation.
    need(role in ROLES)
    cmd = isolate.sandbox("worker", Path("/ipc"))
    pos = cmd.index("--remount-ro")
    dest = str(WORK / "venv")
    cmd[pos:pos] = ["--ro-bind", "/ops", "/ops", "--ro-bind", dest, dest]
    return [*cmd[:-1], "cloud.codex.p21.installer", "invoke", role]


def worker(role):
    disconnected()
    need(role in ROLES)
    _, marker = new_install()
    (wheel,) = (WORK / "source/dist").glob("*.whl")
    send({"build": marker})
    subprocess.run(client_sandbox(role), env={"PATH": PATH}, check=True)
    package.installed_receipt(wheel, WORK / "venv", WORK / "venv/lib/python3.11/site-packages")
    exact(
        artifacts.files(WORK / "venv"),
        dict(sha256=marker["tests"], entries=marker["files"]),
        "POST_IMAGE",
    )
    send("STOPPED_CLEAN")


def inner(role):
    disconnected()
    need(
        role in ROLES
        and not any(
            Path(p).exists()
            for p in (
                "/input",
                "/packets",
                "/reader",
                "/output",
                "/vault",
                "/proof",
                "/scripts",
                "/seeds",
                "/tickets",
                "/workspace/cairn-progress",
            )
        )
    )
    conn = receive()
    port = conn["port"]
    need(
        type(port) is int
        and 0 < port < 65536
        and re.fullmatch("[a-f0-9]{48}", conn["password"])
    )
    python = WORK / "venv/bin/python"
    need(not os.access(WORK / "venv", os.W_OK), "MUTABLE_INSTALL")
    with subprocess.Popen(
        [
            "/usr/bin/systemd-socket-activate",
            f"--listen=127.0.0.1:{port}",
            "/usr/lib/systemd/systemd-socket-proxyd",
            "/ipc/pg.sock",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={},
    ) as relay:
        try:
            env = dict(
                os.environ,
                CAIRN_DSN=f"postgresql://postgres:{conn['password']}@127.0.0.1:{port}/cairn_flash",
                PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
            )
            subprocess.run(
                [
                    python,
                    "-IB",
                    "-c",
                    "import sys,runpy; sys.path.insert(0,sys.argv.pop(1)); "
                    "runpy.run_module(sys.argv.pop(1),run_name='__main__')",
                    str(ROOT),
                    "cloud.codex.p21." + role,
                ],
                cwd=WORK,
                env=env,
                check=True,
            )
        finally:
            relay.terminate()
            relay.wait(timeout=15)


def child_ready():
    import cairn

    need(
        __debug__
        and Path(cairn.__file__).resolve().is_relative_to(sys.prefix)
        and Path(sys.prefix) == WORK / "venv"
    )
    need({name for _, name in socket.if_nameindex()} == {"lo"})
    need(
        not any(
            Path(p).exists()
            for p in (
                "/input",
                "/packets",
                "/reader",
                "/output",
                "/vault",
                "/proof",
                "/scripts",
                "/seeds",
                "/tickets",
                "/run/docker.sock",
                "/hub",
                "/workspace/.cairn-p15-private",
                "/workspace/cairn-progress",
            )
        )
    )
    need(
        not {"DEEPSEEK_API_KEY", "OPENAI_API_KEY", "HTTP_PROXY", "HTTPS_PROXY"}
        & os.environ.keys()
    )
    send("READY")


def line(child, timeout=180):
    need(select.select([child.stdout], [], [], timeout)[0], "WORKER_TIMEOUT")
    note = receive(child.stdout)
    if isinstance(note, dict) and set(note) == {"refused"}:
        reasons = note["refused"]
        need(isinstance(reasons, list) and len(reasons) <= 7)
        need(all(re.fullmatch("[a-z0-9_]{2,24}-[0-9]{1,5}", s) for s in reasons))
        print("ISOLATED_FAILURE", *reasons, flush=True)
        raise ValueError("Isolated worker failure")
    return note


@contextmanager
def session(role):
    disconnected()
    with hub.connection() as (ipc, connection):
        with (
            subprocess.Popen(
                mounts(ipc, role),
                env={"PATH": PATH},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            ) as child,
        ):
            try:
                send(connection, child.stdin)
                result = line(child, 420)
                need(set(result) == {"build"})
                exact(line(child), "READY")
                yield child, result["build"]
                send("CLOSE", child.stdin)
                exact(line(child), "DONE")
                exact(line(child), "STOPPED_CLEAN")
                child.stdin.close()
                need(child.wait(timeout=60) == 0 and not child.stdout.read(1), "WORKER_STOP")
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=20)


def stopped(exc):
    here = Path(__file__).parent
    tb = exc.__traceback__
    rows = []
    while tb:
        path = Path(tb.tb_frame.f_code.co_filename)
        if path.parent == here or path.stem in {
            "p20_client",
            "p18_flow",
            "discovery",
            "line",
            "examples",
            "package",
        }:
            rows.append(f"{path.stem}-{tb.tb_lineno}")
        tb = tb.tb_next
    send({"refused": rows[-7:]})


if __name__ == "__main__":
    os.umask(0o077)
    try:
        if sys.argv[1] == "invoke":
            inner(*sys.argv[2:])
        else:
            worker(*sys.argv[1:])
    except Exception as exc:
        stopped(exc)
        raise SystemExit(1) from None
