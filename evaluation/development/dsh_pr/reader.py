"""Run in trusted Cairn's environment against the matching immutable input."""

import json
import os
import subprocess
import sys
from pathlib import Path

w = Path(os.environ["W"])
q = str(int(sys.argv[1]))
here = w / "cases" / q
pg = json.loads((w / "pg.json").read_bytes())["pg"]
assert pg.startswith("postgresql://postgres:") and "@127.0.0.1:" in pg
env = {
    "HOME": str(w / "empty"),
    "PATH": "/usr/bin:/bin",
    "CAIRN_DSN": pg + "dsh_source_" + q,
    "PYTHONDONTWRITEBYTECODE": "1",
    "LANG": "C.UTF-8",
}
p = subprocess.run(
    [
        sys.executable,
        "-I",
        "-B",
        "-m",
        "cairn.cli",
        "--config",
        here / "private/config.json",
        "dsh-recall",
    ],
    input=sys.stdin.buffer.read(65536),
    capture_output=True,
    env=env,
    cwd=here / "base",
    timeout=65,
)
if p.returncode:
    sys.exit(1)
x = json.loads(p.stdout)
assert x["head"] == json.loads((here / "origin.json").read_bytes())["start"]
assert x["revision"] == json.loads((here / "build.json").read_bytes())["memory_revision"]
assert x["project"] == "django"
sys.stdout.buffer.write(p.stdout)
