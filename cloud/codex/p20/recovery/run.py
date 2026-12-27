"""Command-line entry point for the disconnected test fixture. No live transport."""

import hashlib
import json
import os
import re
import socket
import sys
import tempfile
from pathlib import Path

from cloud.codex.p15b.common import ROOT

from . import artifacts, lab, memory
from .virtual import require

HERE = Path(__file__).resolve().parent
ROLES = ("preflight", "cuts", "synthetic", "schedule", "headroom", "memory")
FILES = (
    "cloud/codex/p15/claim.py",
    "cloud/codex/p15/gate.py",
    "cloud/codex/p15/identity.py",
    "cloud/codex/p15b/common.py",
    "cloud/codex/p17/authority.py",
    "cloud/codex/p18/journal.py",
    "cloud/codex/p18/live.py",
    "cloud/codex/p20/recover.sh",
    "cloud/codex/p20/prepare_vm.sh",
    "uv.lock",
    "pyproject.toml",
    "README.md",
)
SUFFIXES = {".py", ".sql", ".sh", ".toml", ".lock", ".json"}


def identity():
    paths = [ROOT / p for p in FILES]
    for d in [
        ROOT / "src/cairn",
        HERE,
        ROOT / "evaluation/development/flash/construction/trial",
        ROOT / "evaluation/development/flash/pilot",
    ]:
        paths.extend(p for p in d.rglob("*") if p.suffix in SUFFIXES and p.is_file())
    hashes = {}
    for p in paths:
        require(p.resolve() == p, "Linked code")
        hashes[p.relative_to(ROOT).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return hashlib.sha256(
        json.dumps(hashes, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()


def preflight(folder):
    require(
        __debug__
        and sys.version_info[:3] == (3, 11, 16)
        and os.geteuid() != 0
        and {n for _, n in socket.if_nameindex()} == {"lo"}
        and not {
            "CAIRN_DSN",
            "GITHUB_ACTIONS",
            "DEEPSEEK_API_KEY",
            "OPENAI_API_KEY",
            "HTTP_PROXY",
            "HTTPS_PROXY",
        }
        & os.environ.keys()
        and not Path("/run/docker.sock").exists(),
        "Lab must be isolated",
    )
    require(
        folder.parent == artifacts.BASE
        and re.fullmatch("check[.][a-zA-Z0-9]{10}", folder.name)
        and not list(folder.iterdir()),
        "Dedicated storage expected",
    )
    artifacts.directory(folder)
    artifacts.validate()
    version = identity()
    print("OFFLINE 70 PACKAGES 1671 ENTRIES VERIFIED", version, flush=True)
    return version


def run(mode, folder):
    require(mode in ROLES, "Unknown rehearsal")
    version = preflight(folder)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = artifacts.BASE / "linux"
        if mode == "memory":
            memory.exercise(root, Path(tmp), identity)
        elif mode != "preflight":
            lab.exercise(mode, root, Path(tmp), identity)
    require(not list(folder.iterdir()) and version == identity(), "Changed or incomplete")
    artifacts.validate()
    print("CLEAN", flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    require(len(sys.argv) == 3, "Missing role")
    run(sys.argv[1], Path(sys.argv[2]))
