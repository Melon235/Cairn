"""Materialize only approved plugin/runtime files. No checkout, model data or user profiles."""

import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CONTROL = "ca66db7e93f24324e183253b32686c562fe68fb1"
ANSWER = "ad35d3e47c9dfbcd61aa9c19dfe4620e3929e22c"
PARTS = ("src/cairn", "integrations/dsh")


def release_files(commit):
    if not re.fullmatch("[a-f0-9]{40}", commit):
        raise ValueError("Pin a full local commit")
    blob = subprocess.check_output(
        ["git", "archive", "--format=tar", commit, "--", *PARTS], cwd=ROOT
    )
    files = {}
    with tarfile.open(fileobj=io.BytesIO(blob)) as archive:
        for entry in archive:
            path = PurePosixPath(entry.name)
            if str(path.parent) not in PARTS or entry.isdir():
                continue
            if not entry.isfile() or ".." in path.parts:
                raise ValueError("Unexpected source")
            if path.suffix in (".py", ".sql", ".mjs") or path.name == "package.json":
                files[str(path)] = archive.extractfile(entry).read()
    if commit == CONTROL:
        old = json.loads((HERE / "evidence/candidate.json").read_bytes())["sha256"]
        for name, digest in old.items():
            data = (
                subprocess.check_output(["git", "show", f"{commit}:{name}"], cwd=ROOT)
                if name in {"uv.lock", "pyproject.toml"}
                else files[name]
            )
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("The original pilot sources have changed")
    return files


def materialize(root, commit):
    """Use the same Python environment for every version, isolated from the subject repo."""
    if commit is None:
        source = ROOT  # Only for a local diagnostic against the working tree.
    else:
        source = root
        for name, data in release_files(commit).items():
            dest = source / name
            dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with dest.open("xb") as f:
                f.write(data)
    launcher = root / "cairn"
    with launcher.open("x") as f:
        f.write(
            f"#!{sys.executable} -IB\n"
            "import sys, pathlib\n"
            f"source = pathlib.Path({str(source / 'src')!r})\n"
            "sys.path.insert(0, str(source))\n"
            "import cairn.cli\n"
            "if pathlib.Path(cairn.cli.__file__) != source/'cairn/cli.py':\n"
            "    raise SystemExit(1)\n"
            "raise SystemExit(cairn.cli.main())\n"
        )
    launcher.chmod(0o700)
    return source / "integrations/dsh", launcher
