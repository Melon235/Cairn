"""Read only a host-approved, Git-tracked Python package manifest. Never load an entry."""

import re
import stat
import tomllib
from dataclasses import dataclass
from pathlib import Path

from ..context import TaskScope
from ..errors import CairnError, require
from ..git import git
from ..models import Commit, Digest, Id, Model, RelativePath
from ..safety import safe_path, scan, sha

MAX_MANIFEST = 64 * 1024
_TARGET = re.compile(r"([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*):([A-Za-z_]\w*)", re.ASCII)
_COMMAND = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")


class Manifest(Model):
    path: RelativePath
    sha256: Digest


class Pins(Model):
    """Provided by the trusted caller. A query cannot override or supply this binding."""

    project: Id
    workspace: Id
    head: Commit
    revision: Commit
    scope: TaskScope = TaskScope()
    manifest: Manifest | None = None
    previous: Commit | None = None


@dataclass(frozen=True)
class Script:
    command: str
    module: str
    symbol: str
    paths: tuple[str, ...]


def _scripts(base: str, raw: bytes) -> tuple[Script, ...]:
    doc = tomllib.loads(raw.decode("utf-8"))
    project = doc.get("project", {})
    require(isinstance(project, dict), "SOURCE_UNVERIFIED")
    scripts = project.get("scripts", {})
    require(isinstance(scripts, dict) and len(scripts) <= 32, "SOURCE_UNVERIFIED")
    tools = doc.get("tool", {})
    require(isinstance(tools, dict), "SOURCE_UNVERIFIED")
    setuptools = tools.get("setuptools", {})
    require(isinstance(setuptools, dict), "SOURCE_UNVERIFIED")
    if "package-dir" in setuptools:
        return ()  # custom resolution is outside the supported layout
    result = []
    for name, spec in scripts.items():
        if not isinstance(spec, str) or len(spec) > 256 or not _COMMAND.fullmatch(name):
            continue
        match = _TARGET.fullmatch(spec)
        if not match:
            continue
        module, symbol = match.groups()
        stem = module.replace(".", "/")
        paths = tuple(
            base + prefix + stem + ext
            for prefix in ("", "src/")
            for ext in (".py", "/__init__.py")
        )
        result.append(Script(name, module, symbol, paths))
    return tuple(result)


def scripts(root: Path, pins: Pins) -> tuple[Script, ...]:
    manifest = pins.manifest
    if manifest is None:
        return ()
    name = manifest.path
    base, _, file = name.rpartition("/")
    require(file == "pyproject.toml", "SOURCE_UNVERIFIED")
    try:
        path = safe_path(root / name)
        info = path.lstat()
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and info.st_size <= MAX_MANIFEST
            and path.resolve() == path,
            "SOURCE_UNVERIFIED",
        )
        with path.open("rb") as handle:
            raw = handle.read(MAX_MANIFEST + 1)
        require(
            len(raw) <= MAX_MANIFEST and sha(raw) == manifest.sha256,
            "SOURCE_UNVERIFIED",
        )
        row = git(root, "ls-tree", "-z", pins.head, "--", name)
        meta, sep, actual = row.partition(b"\t")
        require(
            sep and actual == name.encode() + b"\0" and meta.startswith(b"100644 blob "),
            "SOURCE_UNVERIFIED",
        )
        oid = git(root, "hash-object", "--stdin", data=raw).strip()
        require(meta == b"100644 blob " + oid, "SOURCE_UNVERIFIED")
        scan(raw)
        entries = _scripts(base + "/" if base else "", raw)
        if not entries:
            return ()
        # Do not guess between conflicting flat, src, package or module paths.
        # Only inspect exact tree entries, never read any of their contents here.
        paths = sorted({path for e in entries for path in e.paths})
        rows = git(root, "ls-tree", "-z", pins.head, "--", *paths).split(b"\0")
        tracked = {row.partition(b"\t")[2] for row in rows if row}
        return tuple(
            e for e in entries if sum(path.encode() in tracked for path in e.paths) == 1
        )
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        raise CairnError("SOURCE_UNVERIFIED") from exc
