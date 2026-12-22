"""Explicit local import of Python navigation and first-parent history as snapshot facts."""

from collections import defaultdict, deque
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path

from .changes import ChangeRequest, Operation
from .code import read_blobs
from .dsh_exports import MAX_LOCATOR_BYTES, parse_source, symbol_groups
from .errors import CairnError, require
from .git import check_oid, git
from .models import Draft, Scope, Source
from .safety import MAX_FILE, canonical, digest, relative, scan, sha
from .service import MemoryService

HISTORY_TAG = "cairn.history.python.v1"
_MAX_SOURCE = 384 * 1024
_MAX_FACTS = 4096


@dataclass(frozen=True)
class History:
    commits: tuple[str, ...]
    drafts: tuple[Draft, ...]
    skipped: int
    symbols_only: int
    symbol_omissions: int
    binding_entries: int
    binding_files: int
    constant_entries: int
    constant_files: int
    large_files: int
    oversized_files: int
    parse_omissions: int


def _spread(items: list[str]) -> Iterator[str]:
    """Keep both ends of long files before filling the largest remaining gaps."""
    if not items:
        return
    yield items[0]
    if len(items) == 1:
        return
    yield items[-1]
    intervals = deque([(0, len(items) - 1)])
    while intervals:
        left, right = intervals.popleft()
        if right - left > 1:
            middle = (left + right) // 2
            yield items[middle]
            intervals.extend(((left, middle), (middle, right)))


def _select(groups: tuple[list[str], list[str], list[str]]) -> tuple[list[str], int, int, int]:
    # Round-robin only decides what survives the byte cap. Retain deterministic
    # source order within each category and the legacy addresses of old facts.
    selected: set[str] = set()
    budget = 12_000
    for row in zip_longest(*(_spread(group) for group in groups)):
        for line in row:
            if not line:
                continue
            size = len(line.encode())
            if size > MAX_LOCATOR_BYTES or size + 1 > budget:
                continue
            try:
                scan(line.encode())
            except CairnError:
                continue
            selected.add(line)
            budget -= size + 1
        if budget < 4:
            break
    lines = [line for group in groups for line in group if line in selected]
    omitted = sum(map(len, groups)) - len(lines)
    return (
        lines,
        len(selected.intersection(groups[1])),
        len(selected.intersection(groups[2])),
        omitted,
    )


def _files(
    repo: Path, head: str, root: str, *, limit: int | None = _MAX_SOURCE
) -> dict[str, tuple[str, int]]:
    """Discovery for fault attribution keeps the original 384 KiB ceiling."""
    out = {}
    for item in git(repo, "ls-tree", "-rlz", head, "--", root).split(b"\0"):
        if not item:
            continue
        info, raw = item.split(b"\t", 1)
        mode, _, oid, size = info.split()
        if mode not in (b"100644", b"100755") or (limit is not None and int(size) > limit):
            continue
        try:
            path = relative(raw.decode())
        except ValueError:
            continue
        if path.startswith(root + "/") and path.endswith(".py") and len(path) < 225:
            out[path] = (check_oid(oid.decode()), int(size))
    return out


def _log(repo: Path, head: str, depth: int) -> list[tuple[str, str, list[str]]]:
    # Delimit records with a NUL sentinel. A filename cannot contain NUL.
    data = git(
        repo,
        "log",
        "--first-parent",
        f"--max-count={depth}",
        "--format=%x00%H%x00%s",
        "--name-only",
        "--no-renames",
        "-z",
        head,
        "--",
    )
    entries: list[tuple[str, str, list[str]]] = []
    # The extra empty token before each header distinguishes it from a path,
    # even when a commit has no changed files or has an empty subject.
    fields = iter(data.split(b"\0")[:-1])
    for value in fields:
        if not value:
            oid = check_oid(next(fields, b"").decode())
            title = next(fields, b"").decode(errors="replace")
            entries.append((oid, title, []))
        else:
            require(bool(entries), "VERSION_UNRESOLVED")
            entries[-1][2].append(value.removeprefix(b"\n").decode(errors="replace"))
    return entries


def package_test(path: str, source: str) -> bool:
    """Recognize conventional nested Python tests below an explicit package root."""
    file = Path(path).relative_to(source)
    return bool(set(file.parts[:-1]) & {"tests", "test", "testing"}) or (
        file.name == "conftest.py"
        or file.name.startswith("test_")
        or file.name.endswith("_test.py")
    )


def collect(
    repo: Path,
    project: str,
    head: str,
    source: str,
    tests: str,
    depth: int,
    *,
    package_tests: bool = False,
) -> History:
    """No query, PR identifiers or target diff are inputs to materialization."""
    check_oid(head)
    require(1 <= depth <= 4096, "INVALID_REQUEST")
    source, tests = relative(source), relative(tests)
    require(
        not (Path(source).is_relative_to(tests) or Path(tests).is_relative_to(source)),
        "INVALID_REQUEST",
    )
    files = _files(repo, head, source, limit=None)
    test_files = _files(repo, head, tests)
    if package_tests:
        for path in list(files):
            if package_test(path, source):
                entry = files.pop(path)
                if entry[1] <= _MAX_SOURCE:
                    test_files[path] = entry
    oversized = {path for path, (_, size) in files.items() if size > MAX_FILE}
    for path in oversized:
        del files[path]
    require(bool(files), "NOT_FOUND")
    log = _log(repo, head, depth)
    by_path: dict[str, list[str]] = defaultdict(list)
    skipped = 0
    for revision, message, paths in log:
        touched = [p for p in paths if p in files]
        if not touched:
            continue
        # Avoid treating a tree-wide formatting pass as a module-specific lesson.
        if len(touched) > 24:
            skipped += 1
            continue
        try:
            scan(message.encode())
        except CairnError:
            skipped += 1
            continue
        summary = " ".join(message.split())[:220]
        anchors = [p for p in paths if p in test_files][:4]
        history = f"{revision} {summary}"
        if anchors:
            history += " | tests touched: " + ", ".join(anchors)
        for path in touched:
            if len(by_path[path]) < 12:
                by_path[path].append(history)
    # The first-parent window bounds change attribution only. Navigation is
    # pinned to the checkout tree, including files untouched in that window.
    require(len(files) <= _MAX_FACTS, "INVALID_REQUEST")
    drafts = []
    symbols_only = 0
    symbol_omissions = 0
    binding_entries = binding_files = constant_entries = constant_files = 0
    parse_omissions = large_files = 0
    for path, blob in read_blobs(repo, files):
        lines = by_path.get(path, [])
        tree = parse_source(blob)
        parse_omissions += tree is None
        groups = symbol_groups(tree, path) if tree else ([], [], [])
        body, included, constants, omitted = _select(groups)
        symbol_omissions += omitted
        binding_entries += included
        binding_files += bool(included)
        constant_entries += constants
        constant_files += bool(constants)
        large_files += len(blob) > _MAX_SOURCE and bool(body)
        if not lines:
            if not body:
                continue
            symbols_only += 1
        draft = Draft(
            kind="IMPLEMENTATION_FACT",
            title=path,
            body="\n".join([*body, *lines]),
            scope=Scope(paths=(path,), concepts=(HISTORY_TAG,)),
            sources=(
                Source(
                    kind="code",
                    repo=project,
                    code_commit=head,
                    source_id="file",
                    path=path,
                    content_sha256=sha(blob),
                ),
            ),
        )
        scan(canonical(draft))
        drafts.append(draft)
    require(bool(drafts), "NOT_FOUND")
    return History(
        tuple(c[0] for c in log),
        tuple(drafts),
        skipped,
        symbols_only,
        symbol_omissions,
        binding_entries,
        binding_files,
        constant_entries,
        constant_files,
        large_files,
        len(oversized),
        parse_omissions,
    )


def publish(
    service: MemoryService, source: str, tests: str, depth: int, *, package_tests: bool = False
) -> dict[str, object]:
    """Import in bounded, recoverable capture batches. Repeated builds reuse identical facts."""
    bound = service.bound
    state = service.read()
    require(not state.code.dirty, "VERSION_UNRESOLVED")
    history = collect(
        bound.repo,
        bound.project_id,
        state.code.head_commit,
        source,
        tests,
        depth,
        package_tests=package_tests,
    )
    seen = {
        digest(r.model_dump(include=set(Draft.model_fields)))
        for r in state.view.applicable(state.code).values()
        if HISTORY_TAG in r.scope.concepts and r.kind == "IMPLEMENTATION_FACT"
    }
    pending = tuple(d for d in history.drafts if digest(d) not in seen)
    revision = state.revision
    receipts = []
    for i in range(0, len(pending), 32):
        batch = pending[i : i + 32]
        key = "history-" + digest(
            [bound.workspace_id, state.code.fingerprint, revision, [digest(d) for d in batch]]
        )
        request = ChangeRequest(
            project_id=bound.project_id,
            workspace_id=bound.workspace_id,
            change_id=key,
            idempotency_key=key,
            expected_memory_revision=revision,
            code_snapshot=state.code,
            summary="Imported committed Python symbols and historical file/test associations.",
            operations=tuple(Operation(op="create", record=d) for d in batch),
        )
        receipt = service.capture(request)
        require(
            receipt.knowledge_effect == "UPDATED"
            and len(receipt.accepted_ids) == len(batch)
            and service.change_get(key).receipt_id == receipt.receipt_id,
            "MEMORY_NOT_READY",
        )
        revision = receipt.memory_revision
        receipts.append(receipt.receipt_id)
    current = service.read()
    require(current.revision == revision, "REVISION_CONFLICT")
    require(current.code.fingerprint == state.code.fingerprint, "VERSION_UNRESOLVED")
    return {
        "head": current.code.head_commit,
        "memory_revision": revision,
        "commits": len(history.commits),
        "history_sha256": digest(history.commits),
        "skipped_changes": history.skipped,
        "files": len(history.drafts),
        "symbol_only_files": history.symbols_only,
        "symbol_omissions": history.symbol_omissions,
        "binding_entries": history.binding_entries,
        "binding_files": history.binding_files,
        "constant_entries": history.constant_entries,
        "constant_files": history.constant_files,
        "large_files": history.large_files,
        "oversized_files": history.oversized_files,
        "parse_omissions": history.parse_omissions,
        "created": len(pending),
        "receipts": receipts,
        "facts_sha256": digest([digest(d) for d in history.drafts]),
    }
