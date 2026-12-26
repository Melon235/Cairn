"""Opt-in history import. A disposable, local summary can only avoid a no-op import."""

import os
import stat
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .. import dsh_exports, dsh_history, safety
from ..binding import Binding
from ..code import read_blobs, snapshot
from ..errors import CairnError, require
from ..git import ancestor, commit
from ..models import Commit, Digest, Draft
from ..safety import (
    MAX_FILE,
    atomic_write,
    canonical,
    digest,
    private_dir,
    relative,
    safe_path,
    sha,
)
from ..service import Snapshot
from .writer import _HistoryWriter

_FORMAT = 1
_MAX_STAMP = 8192


class _Summary(BaseModel):
    """No text, locators, drafts, receipt IDs, test outputs, or database contents."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    head: Commit
    memory_revision: Commit
    commits: int
    history_sha256: Digest
    skipped_changes: int
    files: int
    symbol_only_files: int
    symbol_omissions: int
    binding_entries: int
    binding_files: int
    constant_entries: int
    constant_files: int
    large_files: int
    oversized_files: int
    parse_omissions: int
    facts_sha256: Digest


class _Stamp(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    scope: Digest
    inputs: Digest
    summary: _Summary
    checksum: Digest


class _Recent(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    entries: tuple[_Stamp, ...] = Field(min_length=1, max_length=4)


def _scope(bound: Binding, source: str, tests: str, depth: int, package_tests: bool) -> str:
    revisions = [
        sha(Path(str(m.__file__)).read_bytes()) for m in (dsh_history, dsh_exports, safety)
    ]
    return digest(
        [
            _FORMAT,
            sys.version,
            revisions,
            bound.model_dump(mode="json"),
            source,
            tests,
            depth,
            package_tests,
        ]
    )


def _location(bound: Binding) -> Path:
    root = private_dir(Path(bound.home) / "history-index")
    require(root.stat().st_mode & 0o077 == 0)
    return safe_path(root / (digest([bound.project_id, bound.workspace_id]) + ".json"))


def _load(bound: Binding, scope: str) -> tuple[_Stamp, ...]:
    try:
        path = _location(bound)
        meta = path.stat()
        if (
            not stat.S_ISREG(meta.st_mode)
            or meta.st_mode & 0o077
            or meta.st_nlink != 1
            or meta.st_uid != os.getuid()
            or not 0 < meta.st_size <= _MAX_STAMP
        ):
            return ()
        with path.open("rb") as f:
            raw = f.read(_MAX_STAMP + 1)
        recent = _Recent.model_validate_json(raw)
        if canonical(recent) != raw:
            return ()
        return tuple(
            s
            for s in recent.entries
            if scope == s.scope
            and s.checksum == digest([scope, s.inputs, s.summary.model_dump()])
        )
    except (CairnError, ValueError, OSError):
        return ()


def _inputs(repo: Path, head: str, source: str, tests: str, depth: int) -> str:
    # HEAD alone does not describe shallow boundaries, missing objects or log formatting.
    files = dsh_history._files(repo, head, source, limit=None)
    readable = {p: pair for p, pair in files.items() if pair[1] <= MAX_FILE}
    return digest(
        [
            dsh_history._log(repo, head, depth),
            dsh_history._files(repo, head, tests),
            files,
            [(name, sha(blob)) for name, blob in read_blobs(repo, readable)],
        ]
    )


def _matches(state: Snapshot, summary: _Summary) -> bool:
    if state.code.head_commit != summary.head:
        return False
    # A hit needs the *entire* ordered draft set, not just matching file names.
    facts = sorted(
        (
            r
            for r in state.view.applicable(state.code).values()
            if r.kind == "IMPLEMENTATION_FACT" and dsh_history.HISTORY_TAG in r.scope.concepts
        ),
        key=lambda r: r.title,
    )
    return (
        len(facts) == summary.files > 0
        and digest([digest(r.model_dump(include=set(Draft.model_fields))) for r in facts])
        == summary.facts_sha256
    )


def _cached(
    owner: _HistoryWriter, stamp: _Stamp, source: str, tests: str, depth: int
) -> _Summary | None:
    repo = owner.bound.repo
    with owner.db.locked() as conn:
        # Read and compare the authenticated binding, Git tree and PostgreSQL projection.
        state = owner._read(conn)
        require(not state.code.dirty, "VERSION_UNRESOLVED")
        if not _matches(state, stamp.summary):
            return None
        if state.revision != stamp.summary.memory_revision:
            # On a branch revisit revalidate against the *current* active view above.
            # Refuse a replay from an unrelated or rolled-back memory repository.
            try:
                ancestor(owner.store.path, stamp.summary.memory_revision, state.revision)
            except CairnError:
                return None
        if _inputs(repo, state.code.head_commit, source, tests, depth) != stamp.inputs:
            return None
        require(snapshot(repo).fingerprint == state.code.fingerprint, "VERSION_UNRESOLVED")
        require(owner.store.head() == state.revision, "REVISION_CONFLICT")
        return stamp.summary.model_copy(update={"memory_revision": state.revision})


def build(
    bound: Binding,
    source: str,
    tests: str = "tests",
    depth: int = 1800,
    *,
    package_tests: bool = False,
    refresh: bool = False,
) -> dict[str, Any]:
    """Rebuild on any miss. Only the normal collector can supply records for writing."""
    source, tests = relative(source), relative(tests)
    require(
        type(depth) is int
        and 1 <= depth <= 4096
        and not (Path(source).is_relative_to(tests) or Path(tests).is_relative_to(source)),
        "INVALID_REQUEST",
    )
    owner = _HistoryWriter(bound)
    scope = _scope(bound, source, tests, depth, package_tests)
    recent = () if refresh else _load(bound, scope)
    if recent:
        head = commit(bound.repo)
        for stamp in recent:
            if stamp.summary.head == head:
                cached = _cached(owner, stamp, source, tests, depth)
                if cached:
                    return dict(**cached.model_dump(), created=0, receipts=[], reused=True)
                break

    report = dsh_history.publish(owner, source, tests, depth, package_tests=package_tests)
    # The projection and receipts are durable before the optional hint is created.
    try:
        summary = _Summary.model_validate({k: report[k] for k in _Summary.model_fields})
        inputs = _inputs(bound.repo, summary.head, source, tests, depth)
        hint = _Stamp(
            scope=scope,
            inputs=inputs,
            summary=summary,
            checksum=digest([scope, inputs, summary.model_dump()]),
        )
        prior = tuple(s for s in recent if s.summary.head != summary.head)
        atomic_write(_location(bound), canonical(_Recent(entries=(hint, *prior[:3]))))
    except (CairnError, OSError, ValueError):
        # Read-only homes, interrupted installations and bad hints do not change a receipt.
        pass
    return dict(**report, reused=False)
