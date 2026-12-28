"""Local PostgreSQL relay. Bind just one transient PG port, never a Docker API."""

import os
import select
import socket
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from cloud.codex.p15b import isolate
from cloud.codex.p15b.common import receive, send

from .core import exact, isolated_main, need


@contextmanager
def connection():
    with socket.socket(socket.AF_UNIX) as stream:
        stream.settimeout(150)
        stream.connect("/hub/open")
        with stream.makefile("rwb") as channel:
            send("ONE", channel)
            note = receive(channel)
            try:
                yield Path("/hub/db"), note
            finally:
                send("RELEASE", channel)
                exact(receive(channel), "CLEAN")


def serve(root, stream):
    with stream.makefile("rwb") as pipe:
        stream.settimeout(2400)
        exact(receive(pipe), "ONE")
        ipc = root / "db"
        ipc.mkdir(mode=0o700)
        with isolate.database(ipc) as info:
            send(info, pipe)
            exact(receive(pipe), "RELEASE")
        (ipc / "pg.sock").unlink(missing_ok=True)
        ipc.rmdir()
        send("CLEAN", pipe)


def main():
    command = sys.argv[1:]
    need(
        command[0] == "/usr/bin/bwrap"
        and "--unshare-net" in command
        and "--clearenv" in command
    )
    need("/run/docker.sock" not in command and "/var/run/docker.sock" not in command)
    need("GITHUB_ACTIONS" not in os.environ and len(command) > 25)
    need(
        command[-2:]
        in (
            ["cloud.codex.p21.review", "smoke"],
            ["cloud.codex.p21.review", "collect"],
            ["cloud.codex.p21.dress", "smoke"],
            ["cloud.codex.p21.dress", "exercise"],
        )
    )
    with (
        tempfile.TemporaryDirectory(dir="/tmp", prefix="p21-pg-") as tmp,
        socket.socket(socket.AF_UNIX) as sock,
    ):
        root = Path(tmp)
        sock.bind(str(root / "open"))
        sock.listen(1)
        start = command.index("--chdir")
        command[start:start] = ["--ro-bind", tmp, "/hub"]
        with subprocess.Popen(command, env={}, stdin=subprocess.DEVNULL) as child:
            try:
                while child.poll() is None:
                    if select.select([sock], [], [], 0.25)[0]:
                        with sock.accept()[0] as stream:
                            serve(root, stream)
                need(child.returncode == 0 and not (root / "db").exists(), "RELAY_EXIT")
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=30)
    print("DATABASES_CLOSED", flush=True)


if __name__ == "__main__":
    isolated_main(main)
