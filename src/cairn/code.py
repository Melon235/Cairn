"""Capture code identity without persisting patches or untracked content."""

import hashlib
import io
from collections.abc import Iterator, Mapping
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


def read_blobs(
    root: Path, entries: Mapping[str, tuple[str, int]]
) -> Iterator[tuple[str, bytes]]:
    """Read ls-tree objects in bounded batches. Match every blob header to its entry."""
    pending: list[tuple[str, str, int]] = []
    total = 0

    def read() -> Iterator[tuple[str, bytes]]:
        batch = "".join(oid + "\n" for _, oid, _ in pending).encode()
        raw = git(root, "cat-file", "--batch", data=batch, error="SOURCE_UNVERIFIED")
        stream = io.BytesIO(raw)
        for path, oid, size in pending:
            require(stream.readline() == f"{oid} blob {size}\n".encode(), "SOURCE_UNVERIFIED")
            data = stream.read(size)
            require(len(data) == size and stream.read(1) == b"\n", "SOURCE_UNVERIFIED")
            yield path, data
        require(not stream.read(1), "SOURCE_UNVERIFIED")

    for name, (oid, size) in sorted(entries.items()):
        require(0 <= size <= MAX_FILE, "SOURCE_UNVERIFIED")
        if len(pending) >= 256 or total + size > 4 * MAX_FILE:
            yield from read()
            pending.clear()
            total = 0
        pending.append((name, check_oid(oid), size))
        total += size
    if pending:
        yield from read()


def source_digests(root: Path, code_commit: str, paths: set[str]) -> dict[str, str]:
    """Committed regular files only. Missing or ineligible entries stay absent."""
    verify_repo(root)
    require_commit(root, code_commit)
    names = sorted(relative(name) for name in paths)
    entries: dict[str, tuple[str, int]] = {}
    for i in range(0, len(names), 128):
        part = names[i : i + 128]
        wanted = {p.encode() for p in part}
        raw = git(root, "ls-tree", "-lz", code_commit, "--", *part, error="SOURCE_UNVERIFIED")
        for item in raw.split(b"\0"):
            meta, _, name = item.partition(b"\t")
            if name not in wanted or not meta.startswith((b"100644 blob ", b"100755 blob ")):
                continue
            _, _, oid, size = meta.split()
            if size.isdigit() and int(size) <= MAX_FILE:
                entries[name.decode()] = (check_oid(oid.decode()), int(size))
    return {path: sha(blob) for path, blob in read_blobs(root, entries)}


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
