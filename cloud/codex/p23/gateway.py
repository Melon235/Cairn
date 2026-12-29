"""Fixed disposable database relay for the companion control and readiness checks."""

import os
import select
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from cloud.codex.p15b.common import PATH
from cloud.codex.p21 import hub
from cloud.codex.p21.core import exact, need
from cloud.codex.p22 import reap

from . import common

MODES = {"pairs": "pairs", "readiness": "readiness", "tryout": "tryout"}


def serve(cmd):
    need("GITHUB_ACTIONS" not in os.environ)
    need(cmd[0] == "/usr/bin/bwrap" and cmd[-1] in MODES)
    exact(cmd[-2], "cloud.codex.p23." + MODES[cmd[-1]])
    need(all(k in cmd for k in ("--unshare-net", "--die-with-parent", "--clearenv")))
    need(not any("docker.sock" in v for v in cmd))
    count = 0
    with (
        tempfile.TemporaryDirectory(prefix="p23-controls-") as tmp,
        socket.socket(socket.AF_UNIX) as server,
    ):
        base = Path(tmp)
        server.bind(tmp + "/open")
        server.listen(1)
        pos = cmd.index("--chdir")
        cmd[pos:pos] = ["--ro-bind", tmp, "/hub"]
        with subprocess.Popen(cmd, env={}, stdin=subprocess.DEVNULL) as child:
            try:
                while child.poll() is None:
                    if select.select([server], [], [], 0.25)[0]:
                        with server.accept()[0] as stream:
                            hub.serve(base, stream)
                        count += 1
                need(child.returncode == 0 and not (base / "db").exists(), "CONTROL_EXIT")
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(30)
    print("DATABASES_CLOSED", count, flush=True)


if __name__ == "__main__":
    phase, *command = sys.argv[1:]
    if phase == "supervise":
        raise SystemExit(
            reap.run(
                [sys.executable, "-B", "-m", "cloud.codex.p23.gateway", "serve", *command],
                {"PATH": PATH},
            )
        )
    exact(phase, "serve")
    common.run(lambda: serve(command))
