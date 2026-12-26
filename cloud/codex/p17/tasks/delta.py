"""Allow only published, single-path changes to a fresh, disposable checkout."""

import subprocess

from materials import HERE, require, sha

PATCHES = {
    "paths-write": "src/dotenv/main.py",
    "paths-read": "src/dotenv/parser.py",
    "empty-get": "src/dotenv/cli.py",
    "empty-comment": "src/dotenv/parser.py",
}


def apply(root, label):
    target = PATCHES[label]
    change = (HERE / "patches" / (label + ".patch")).read_bytes()
    before = sha((root / target).read_bytes())
    for flags in (["--check"], []):
        subprocess.run(
            ["git", "apply", "--whitespace=error-all", *flags, "--include=" + target, "-"],
            cwd=root,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1"},
            input=change,
            capture_output=True,
            check=True,
            timeout=10,
        )
    require(sha((root / target).read_bytes()) != before, "No change")
