"""Check the precommitted second build; bind only those exact bytes in the observation."""

import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

from cloud.codex.p21.core import ROOT, decode, directory, exact, file, need, sha

HERE = Path(__file__).resolve().parent
STAGE = Path("/workspace/cairn-progress/P22/J/edition")
REGISTERED = "9f91ce2234e440390794a724b7f1574c93009c4375dda42092f045f9f5ee8ff0"
SOURCES = ("__init__", "bridge", "dispatch", "handover", "reports", "use")
TOOLS = ("lab.sh", "release.sh", "paired.sh")
FILES = {
    **{
        f"cairn_continuity/{name}.py": ROOT / "src/cairn_continuity" / (name + ".py")
        for name in SOURCES
    },
    **{name: HERE / name for name in TOOLS},
    **{
        name: ROOT / "tests/unit" / name
        for name in ("test_p22_switch.py", "test_p22_headings.py")
    },
    "continuity.md": ROOT / "docs/continuity.md",
}


def checked(*, installed):
    stamp = file(HERE / "candidate.json")
    exact(sha(stamp), REGISTERED)
    registered = decode(stamp)
    exact(sorted(registered), sorted(FILES))
    if not installed:
        directory(STAGE)
    content = {}
    for key, destination in FILES.items():
        body = file(destination if installed else STAGE / key)
        exact(sha(body), registered[key], "DIFFERENT_BUILD")
        content[key] = body
    return content


def overlay(raw, location):
    # Leave the registered shell, sandbox, controller and privileges intact. Bind
    # the candidate file bytes over the matching read-only paths in that namespace.
    marker = '--ro-bind "$PWD" "$PWD" "${results[@]}"'
    exact(raw.count(marker), 1)
    args = []
    for key, target in FILES.items():
        if key.startswith("cairn_continuity/") or key in TOOLS:
            args.extend(["--ro-bind", str(location / key), str(target)])
    return raw.replace(marker, marker + " " + shlex.join(args))


def run(mode):
    need(mode in ("unseen-smoke", "current-unseen"))
    content = checked(installed=False)
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="p22-scope-") as tmp:
        local = Path(tmp)
        for key, body in content.items():
            p = local / key
            p.parent.mkdir(exist_ok=True, mode=0o700)
            with p.open("xb") as out:
                out.write(body)
            p.chmod(0o400)
            exact(sha(file(p)), sha(body))
        source = overlay(content["lab.sh"].decode("utf8"), local)
        env = dict(PATH="/usr/local/bin:/usr/bin:/bin", LANG="C.UTF-8")
        proc = subprocess.run(
            ["/usr/bin/bash", "-c", source, "candidate", mode],
            env=env,
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        return proc.returncode


if __name__ == "__main__":
    os.umask(0o077)
    (mode,) = sys.argv[1:]
    need("GITHUB_ACTIONS" not in os.environ)
    raise SystemExit(run(mode))
