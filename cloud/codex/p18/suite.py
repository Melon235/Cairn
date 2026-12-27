"""Run installed offline candidates with the existing disposable PostgreSQL supervisor."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from cloud.codex.p15b import isolate
from cloud.codex.p15b.common import PATH, send
from cloud.codex.p17 import suite
from evaluation.development.flash.construction.trial.ledger import require

CASES = {
    name: (f"p18_search.py::test_{name}",) for name in ("reference", "candidate", "review")
}
CASES["boundaries"] = ("p18_boundaries.py",)
CASES["compat"] = ("p18_compat.py",)
CASES["flow-check"] = ("p18_flow.py::test_line[envscan-B]",)
CASES["flow"] = ("p18_flow.py",)
CASES["flow-guard"] = ("p18_inputs.py",)
CASES["flow-web"] = (
    "p18_flow.py::test_line[notebook_api-B]",
    "p18_flow.py::test_line[room_api-B]",
)
CASES["flow-empty"] = ("p18_flow.py::test_line[envscan-G]",)


def supervisor(group):
    with tempfile.TemporaryDirectory() as tmp:
        ipc = Path(tmp)
        with isolate.database(ipc) as connection:
            cmd = isolate.sandbox("worker", ipc)
            i = cmd.index("--remount-ro")
            paths = ["/ops"]
            if group not in ("flow", "flow-check", "flow-empty", "flow-web"):
                paths.append("/input")
            if group == "flow-guard":
                paths.append("/extra")
            for path in paths:
                cmd[i:i] = ["--ro-bind", path, path]
            cmd[i:i] = ["--ro-bind", str(suite.CACHE), "/uv"]
            with subprocess.Popen(
                [*cmd[:-1], "cloud.codex.p18.suite", "installed", group],
                env={"PATH": PATH},
                stdin=subprocess.PIPE,
            ) as child:
                send(connection, child.stdin)
                child.stdin.close()
                result = child.wait()
    print("CLEAN" if result == 0 else "CLEAN_AFTER_FAILURE", flush=True)
    require(result == 0, "Offline suite stopped")


if __name__ == "__main__":
    os.umask(0o077)
    role, group = sys.argv[1:]
    require(
        __debug__
        and group in CASES
        and not {"CAIRN_DSN", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "GITHUB_ACTIONS"}
        & os.environ.keys(),
        "Unexpected environment",
    )
    if role == "installed":
        suite.CASES[group] = CASES[group]
        suite.installed(group)
    else:
        require(role == "supervisor", "Unknown role")
        supervisor(group)
