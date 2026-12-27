"""Bind the loopback-only execution stack to a recursive manifest and a specific replica."""

import stat

from cloud.codex.p15b.common import ROOT
from cloud.codex.p17.recovery import Fenced
from evaluation.development.flash.construction.trial.base import digest, sha
from evaluation.development.flash.construction.trial.ledger import require

from .broker import Client
from .journal import VERSION

TREES = ("src", "cloud/codex", "tests", "integrations/dsh", "evaluation", "scripts")
FILES = ("Makefile", "pyproject.toml", "uv.lock", "MANIFEST.in", "README.md")


def sources(root=ROOT):
    """Code, locks, fixtures and configuration, including nested packages and trial tools.

    Markdown reports and generated score tables in cloud/codex can be written after
    validation. Released build inputs elsewhere are covered, apart from bytecode caches.
    """
    result = {}
    paths = [root / name for name in FILES]
    for name in TREES:
        base = root / name
        require(base.is_dir() and base.resolve() == base, "Missing tree")
        for path in sorted(base.rglob("*")):
            require(not path.is_symlink(), "Unexpected link")
            if path.is_dir() or "__pycache__" in path.parts:
                continue
            if name == "cloud/codex" and path.suffix in {".md", ".csv"}:
                continue
            paths.append(path)
    for path in paths:
        info = path.lstat()
        require(
            stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and path.resolve() == path,
            "Unexpected source",
        )
        result[str(path.relative_to(root))] = [
            stat.S_IMODE(info.st_mode) & 0o111,
            sha(path.read_bytes()),
        ]
    return result


class Replicated(Fenced):
    def __init__(self, root, witness, key, authority):
        super().__init__(root, witness, key, authority)
        require(type(authority) is Client, "Replicated offline witness required")
        self.manifest = digest(sources())
        self.binding = digest(
            [
                VERSION,
                self.binding,
                self.manifest,
                str(authority.root),
                str(authority.authority_path),
            ]
        )

    def append(self, action, **fields):
        if action in {"begin", "dispatch", "decision", "close"}:
            require(digest(sources()) == self.manifest, "Sources changed")
        return super().append(action, **fields)

    def locked(self):
        require(digest(sources()) == self.manifest, "Sources changed")
        return super().locked()
