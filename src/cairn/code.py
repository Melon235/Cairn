"""Capture code identity without persisting patches or untracked content."""

import hashlib
from pathlib import Path

from .errors import require
from .git import ancestor, check_oid, commit, git, require_commit
from .models import CodeSnapshot, Source, now
from .safety import MAX_FILE, digest, relative, safe_path, sha


def verify_repo(root: Path) -> None:
    require(safe_path(root) == root)
    safe_path(root / ".git")
    actual = git(root, "rev-parse", "--show-toplevel", error="PROJECT_NOT_BOUND")
    require(actual.rstrip(b"\n").decode() == str(root), "PROJECT_NOT_BOUND")
    require(
        git(root, "rev-parse", "--show-object-format").strip() == b"sha1", "VERSION_UNRESOLVED"
    )


def snapshot(root: Path) -> CodeSnapshot:
    verify_repo(root)
    head = commit(root)
    # diff deliberately ignores assume-unchanged / sparse index entries and
    # only describes dirty gitlinks coarsely. Do not certify those snapshots.
    for entry in git(root, "ls-files", "-v", "--stage", "-z").split(b"\0"):
        if entry:
            tag, mode, _, stage = entry.partition(b"\t")[0].split()
            require(tag == b"H" and mode != b"160000" and stage == b"0", "VERSION_UNRESOLVED")
    # Include both staged and unstaged changes, even when one undoes the other.
    flags = ("--binary", "--no-ext-diff", "--no-textconv", "--no-renames", "--no-color")
    staged = git(root, "diff", *flags, "--cached", head, "--")
    unstaged = git(root, "diff", *flags, "--")
    untracked: list[tuple[str, str]] = []
    for raw in git(root, "ls-files", "-z", "--others", "--exclude-standard").split(b"\0"):
        if not raw or raw == b".cairn/project.yaml":
            continue
        name = relative(raw.decode())
        path = safe_path(root / name)
        require(path.is_file(), "VERSION_UNRESOLVED")
        with path.open("rb") as handle:
            untracked.append((name, hashlib.file_digest(handle, "sha256").hexdigest()))
    require(commit(root) == head, "VERSION_UNRESOLVED")
    return CodeSnapshot(
        head_commit=head,
        captured_at=now(),
        validation_state="source_checked",
        dirty_patch_sha256=digest([sha(staged), sha(unstaged)]) if staged or unstaged else None,
        untracked_manifest_sha256=digest(sorted(untracked)) if untracked else None,
    )


def source_digest(root: Path, code_commit: str, name: str) -> str:
    path = relative(name)
    verify_repo(root)
    require_commit(root, code_commit)
    raw = git(
        root, "ls-tree", "-z", check_oid(code_commit), "--", path, error="SOURCE_UNVERIFIED"
    )
    meta, _, found = raw.partition(b"\t")
    require(
        found == path.encode() + b"\0" and meta.startswith((b"100644 blob ", b"100755 blob ")),
        "SOURCE_UNVERIFIED",
    )
    oid = check_oid(meta.split()[2].decode())
    require(int(git(root, "cat-file", "-s", oid)) <= MAX_FILE, "SOURCE_UNVERIFIED")
    return sha(git(root, "cat-file", "blob", oid))


def verify_sources(
    root: Path,
    project_id: str,
    head: str,
    sources: tuple[Source, ...],
    *,
    preserved: tuple[Source, ...] = (),
) -> None:
    for source in sources:
        require(source.repo == project_id)
        if source in preserved:
            ancestor(root, source.code_commit, head)
        else:
            require(source.code_commit == head, "SOURCE_UNVERIFIED")
        require(
            source_digest(root, source.code_commit, source.path) == source.content_sha256,
            "SOURCE_UNVERIFIED",
        )
