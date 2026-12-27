"""Verify reviewed, public Alpine packages and a program-only PostgreSQL export."""

import hashlib
import json
import os
import stat
import sys
from pathlib import Path

BASE = Path("/workspace/cairn-progress/P20/D")
LOCK = Path(__file__).resolve().with_name("versions.json")
DIGEST = "a483d8d0ba4da178fa4c76a4e8290bf8ba2ab5b7e23703fdf016799e0f77367f"


def require(ok):
    if not ok:
        raise ValueError("Unverified lab input")


def content(path):
    require(path.resolve() == path and path.is_file() and path.stat().st_nlink == 1)
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def directory(root):
    info = root.lstat()
    require(
        root.resolve() == root
        and root.is_dir()
        and info.st_uid == os.getuid()
        and stat.S_IMODE(info.st_mode) == 0o700
    )


def files(root):
    """Include permissions, directory contents and symlink targets. Never traverse links."""
    directory(root)
    values = []
    for p in sorted(root.rglob("*")):
        meta = p.lstat()
        mode = meta.st_mode
        require(meta.st_uid == os.getuid())
        if stat.S_ISLNK(mode):
            value = os.readlink(p)
        elif stat.S_ISDIR(mode):
            value = ""
        else:
            require(stat.S_ISREG(mode))
            value = content(p)
        values.append([p.relative_to(root).as_posix(), mode, value])
    data = json.dumps(values, ensure_ascii=True, separators=(",", ":")).encode()
    return dict(entries=len(values), sha256=hashlib.sha256(data).hexdigest())


def packages(root):
    directory(root)
    out = {}
    for path in sorted(root.iterdir()):
        require(path.is_file() and path.suffix == ".apk" and path.stat().st_uid == os.getuid())
        out[path.name] = content(path)
    return out


def validate(part="all"):
    require(part in ("all", "apk") and content(LOCK) == DIGEST)
    reference = json.loads(LOCK.read_bytes())
    expected = reference["packages"]
    require(len(expected) == 70 and packages(BASE / "packages") == expected)
    if part == "all":
        require(files(BASE / "linux") == reference["linux"])
        require(content(BASE / "pg-runtime.tar") == reference["postgres"])
    return reference


if __name__ == "__main__":
    require(__debug__ and len(sys.argv) == 2 and not os.getenv("GITHUB_ACTIONS"))
    validate(sys.argv[1])
    print("VERIFIED", sys.argv[1])
