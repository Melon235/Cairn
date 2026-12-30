"""Rebuild a frozen client in a disposable namespace for each participant."""

import os
import re
import select
import socket
import subprocess
import sys
import tempfile
from contextlib import contextmanager, nullcontext
from pathlib import Path

from cloud.codex.p15b import isolate
from cloud.codex.p15b.common import PATH, ROOT, receive, send
from cloud.codex.p20.recovery import artifacts, package
from cloud.codex.p21 import hub, installer
from cloud.codex.p21.core import disconnected, exact, need
from cloud.codex.p22 import reap
from cloud.codex.p23 import common

from . import install

CLIENTS = {"native": "editor", "memory": "editor", "report": "observe", "history": "observe"}
ALLOWED = {
    "smoke": "measure",
    "old": "measure",
    "history": "measure",
    "cases": "measure",
    "checkedit": "modify",
    "edits": "modify",
}
HERE = "cloud.codex.p24."


def relay(command):
    """The only host service is a fixed ephemeral DB. No shell, path or image in IPC."""
    need("GITHUB_ACTIONS" not in os.environ)
    need(command[0] == "/usr/bin/bwrap" and command[-1] in ALLOWED)
    exact(command[-2], HERE + ALLOWED[command[-1]])
    need(all(k in command for k in ("--unshare-net", "--die-with-parent", "--clearenv")))
    need(not any("docker.sock" in arg for arg in command))
    count = 0
    with (
        tempfile.TemporaryDirectory(prefix="p24-hub-") as tmp,
        socket.socket(socket.AF_UNIX) as sock,
    ):
        root = Path(tmp)
        sock.bind(str(root / "open"))
        sock.listen(1)
        i = command.index("--chdir")
        command[i:i] = ["--ro-bind", tmp, "/hub"]
        with subprocess.Popen(command, env={}, stdin=subprocess.DEVNULL) as child:
            try:
                while child.poll() is None:
                    if select.select([sock], [], [], 0.25)[0]:
                        with sock.accept()[0] as stream:
                            hub.serve(root, stream)
                            count += 1
                need(child.returncode == 0 and not (root / "db").exists(), "CONTROLLER_EXIT")
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(30)
    print("DATABASES_CLOSED", count, flush=True)


def sandbox(role, ipc, installed=False):
    need(role in CLIENTS)
    exact(ipc is None, role == "native")
    cmd = isolate.sandbox("worker", ipc)
    pos = cmd.index("--remount-ro")
    for path in ["/ops", install.VENV] if installed else ["/ops", package.CACHE / "uv"]:
        cmd[pos:pos] = ["--ro-bind", str(path), str(path)]
    return [*cmd[:-1], HERE + "lab", "use" if installed else "build", role]


def build(role):
    disconnected()
    wheel, marker = install.build()
    send({"image": marker})
    subprocess.run(
        sandbox(role, None if role == "native" else Path("/ipc"), True),
        env={"PATH": PATH},
        check=True,
    )
    install.receipt(wheel)
    exact(
        artifacts.files(install.VENV),
        {k: marker[k] for k in ("entries", "sha256")},
        "INSTALL_CHANGED",
    )
    send("INTACT")


def launch(role, env):
    subprocess.run(
        [
            install.VENV / "bin/python",
            "-IB",
            "-c",
            "import sys,runpy;sys.path.insert(0,sys.argv.pop(1));"
            "runpy.run_module(sys.argv.pop(1),run_name='__main__')",
            str(ROOT),
            HERE + CLIENTS[role],
        ],
        cwd=install.WORK,
        env=env,
        check=True,
    )


def use(role):
    disconnected()
    need(role in CLIENTS and not os.access(install.VENV, os.W_OK))
    need(
        not any(
            Path("/" + p).exists()
            for p in (
                "out",
                "labels",
                "subjects",
                "measure",
                "old",
                "history",
                "seal",
                "cases",
                "source",
                "hub",
                "vault",
                "inputs",
                "builders",
                "judge",
                "authority",
                "evidence",
                "archive",
                "witness",
                "sealed",
                "audit",
                "response",
                "batches",
            )
        )
    )
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    if role == "native":
        need(not Path("/ipc").exists() and "CAIRN_DSN" not in env)
        return launch(role, env)
    need((Path("/ipc") / "pg.sock").is_socket())
    info = receive()
    port = info["port"]
    need(
        type(port) is int
        and 0 < port < 65536
        and re.fullmatch("[a-f0-9]{48}", info["password"])
    )
    with subprocess.Popen(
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
    ) as proxy:
        try:
            env["CAIRN_DSN"] = (
                f"postgresql://postgres:{info['password']}@127.0.0.1:{port}/cairn_flash"
            )
            launch(role, env)
        finally:
            proxy.terminate()
            proxy.wait(15)


@contextmanager
def session(role):
    disconnected()
    database = nullcontext((None, None)) if role == "native" else hub.connection()
    with (
        database as (ipc, info),
        subprocess.Popen(
            sandbox(role, ipc),
            env={"PATH": PATH},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        ) as child,
    ):
        try:
            if info is not None:
                send(info, child.stdin)
            result = installer.line(child, 480)
            exact(list(result), ["image"])
            exact(installer.line(child), "READY")
            yield child, result["image"]
            send("CLOSE", child.stdin)
            exact(installer.line(child), "DONE")
            exact(installer.line(child), "INTACT")
            child.stdin.close()
            need(child.wait(timeout=60) == 0 and not child.stdout.read(1), "WORKER_EXIT")
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(30)


def isolated(callback):
    os.umask(0o077)
    try:
        callback()
    except Exception as exc:
        items = [
            v.split("/")[-1] for v in common.frames(exc) if re.fullmatch(r"[\w/]+-\d+", v)
        ][-7:]
        send({"refused": items})
        raise SystemExit(1) from None


if __name__ == "__main__":
    mode, *args = sys.argv[1:]
    if mode == "supervise":
        raise SystemExit(
            reap.run([sys.executable, "-B", "-m", HERE + "lab", "relay", *args], {"PATH": PATH})
        )
    if mode == "relay":
        common.run(lambda: relay(args))
    else:
        isolated(lambda: {"build": build, "use": use}[mode](*args))
