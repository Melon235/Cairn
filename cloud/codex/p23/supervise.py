"""Reap this invocation's descendants without changing the isolation or exit status."""

import os
import sys

from cloud.codex.p21.core import need
from cloud.codex.p22.reap import run

if __name__ == "__main__":
    cmd = sys.argv[1:]
    need(cmd[0] == "/usr/bin/bwrap" and "--clearenv" in cmd and "--die-with-parent" in cmd)
    need(
        ("--unshare-net" in cmd or "--unshare-all" in cmd)
        and "GITHUB_ACTIONS" not in os.environ
    )
    need(cmd[-2].startswith("cloud.codex.p23.") and not any("docker.sock" in a for a in cmd))
    raise SystemExit(run(cmd, {}))
