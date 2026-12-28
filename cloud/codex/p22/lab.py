"""No network inside observations. A host helper can only lend one disposable DB socket."""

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
from cloud.codex.p21.core import Stop, disconnected, exact, need

from . import install

HERE = Path(__file__).resolve().parent
ROLES = {"observe", "session_cases", "factor", "native", "historical", "onsite", "journey"}
ALLOWED = {("cloud.codex.p22.replay", mode) for mode in ("smoke", "collect")}
ALLOWED.add(("cloud.codex.p22.sessions", "sessions"))
ALLOWED.add(("cloud.codex.p22.journeys", "journeys"))
ALLOWED.update(
    ("cloud.codex.p22.unseen", mode) for mode in ("unseen-smoke", "unseen", "remaining")
)
ALLOWED.update(("cloud.codex.p22.field", mode) for mode in ("field-smoke", "field"))
ALLOWED.update(("cloud.codex.p22.factors", mode) for mode in ("factor-smoke", "factors"))


def relay(command):
    """No shell or upstream input controls the Docker invocation."""
    need(command[0] == "/usr/bin/bwrap" and tuple(command[-2:]) in ALLOWED)
    need(all(f in command for f in ("--unshare-net", "--clearenv", "--die-with-parent")))
    need(not any("docker.sock" in v for v in command))
    need("GITHUB_ACTIONS" not in os.environ)
    with (
        tempfile.TemporaryDirectory(prefix="p22-hub-") as tmp,
        socket.socket(socket.AF_UNIX) as sock,
    ):
        root = Path(tmp)
        sock.bind(str(root / "open"))
        sock.listen(1)
        pos = command.index("--chdir")
        command[pos:pos] = ["--ro-bind", tmp, "/hub"]
        with subprocess.Popen(command, env={}, stdin=subprocess.DEVNULL) as child:
            try:
                while child.poll() is None:
                    if select.select([sock], [], [], 0.25)[0]:
                        with sock.accept()[0] as stream:
                            hub.serve(root, stream)
                need(child.returncode == 0 and not (root / "db").exists(), "CONTROLLER_EXIT")
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(30)
    print("DATABASES_CLOSED", flush=True)


def command(role, ipc, *, installed=False):
    need(role in ROLES)
    cmd = isolate.sandbox("worker", ipc)
    pos = cmd.index("--remount-ro")
    read_only = ["/ops", install.VENV if installed else package.CACHE / "uv"]
    for path in read_only:
        cmd[pos:pos] = ["--ro-bind", str(path), str(path)]
    return [*cmd[:-1], "cloud.codex.p22.lab", "use" if installed else "build", role]


def worker(role):
    disconnected()
    artifact, marker = install.build()
    send({"image": marker})
    subprocess.run(
        command(role, None if role == "native" else Path("/ipc"), installed=True),
        env={"PATH": PATH},
        check=True,
    )
    install.receipt(artifact)
    exact(
        artifacts.files(install.VENV),
        {k: marker[k] for k in ("entries", "sha256")},
        "INSTALL_CHANGED",
    )
    send("INTACT")


def use(role):
    disconnected()
    need(role in ROLES and not os.access(install.VENV, os.W_OK))
    need(
        not any(
            Path(p).exists()
            for p in ("/output", "/materials", "/hub", "/keys", "/audit", "/subjects")
        )
    )
    if role == "native":
        need(not Path("/ipc").exists() and "CAIRN_DSN" not in os.environ)
        return launch("factor", dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"))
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
            env = dict(
                os.environ,
                CAIRN_DSN=f"postgresql://postgres:{info['password']}@127.0.0.1:{port}/cairn_flash",
                PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
            )
            launch(role, env)
        finally:
            proxy.terminate()
            proxy.wait(15)


def launch(role, env):
    subprocess.run(
        [
            install.VENV / "bin/python",
            "-IB",
            "-c",
            "import sys,runpy;sys.path.insert(0,sys.argv.pop(1));"
            "runpy.run_module(sys.argv.pop(1),run_name='__main__')",
            str(ROOT),
            "cloud.codex.p22." + role,
        ],
        env=env,
        cwd=install.WORK,
        check=True,
    )


@contextmanager
def _process(role, ipc):
    # Framed reads poll the pipe. Buffered read-ahead could hide a second frame.
    with subprocess.Popen(
        command(role, ipc),
        env={"PATH": PATH},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
    ) as child:
        try:
            yield child
            child.stdin.close()
            need(child.wait(timeout=60) == 0 and not child.stdout.read(1), "WORKER_EXIT")
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(30)


@contextmanager
def session(role):
    disconnected()
    context = nullcontext((None, None)) if role == "native" else hub.connection()
    with context as (ipc, info), _process(role, ipc) as child:
        if role != "native":
            send(info, child.stdin)
        result = installer.line(child, 420)
        exact(list(result), ["image"])
        exact(installer.line(child), "READY")
        yield child, result["image"]
        send("CLOSE", child.stdin)
        exact(installer.line(child), "DONE")
        exact(installer.line(child), "INTACT")


def frames(exc):
    tb = exc.__traceback__
    items = []
    while tb:
        p = Path(tb.tb_frame.f_code.co_filename)
        if (
            p.parent in {HERE, Path(installer.__file__).parent}
            or p.parent.name == "cairn_continuity"
        ):
            items.append(f"{p.stem}-{tb.tb_lineno}")
        tb = tb.tb_next
    return items[-7:]


def isolated(call, *, child=False):
    os.umask(0o077)
    try:
        call()
    except Exception as exc:
        if child:
            send({"refused": frames(exc)})
        else:
            tag = (
                str(exc)
                if isinstance(exc, Stop) and re.fullmatch(r"[A-Z_0-9]+", str(exc))
                else type(exc).__name__
            )
            print("STOP", tag, *frames(exc), flush=True)
        raise SystemExit(1) from None


if __name__ == "__main__":
    if sys.argv[1] == "relay":
        isolated(lambda: relay(sys.argv[2:]))
    else:
        isolated(lambda: {"build": worker, "use": use}[sys.argv[1]](*sys.argv[2:]), child=True)
