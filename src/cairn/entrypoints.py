"""Bounded read-only Python navigation for a trusted local checkout. Never import it."""

import ast
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

from .checks import TestLocator
from .errors import CairnError
from .git import git
from .models import Digest, Label, Model, RelativePath, Source
from .safety import relative, safe_path, sha

_MAX_PARSE = 256 * 1024
_MAX_TOTAL = 4 * 1024 * 1024
_MAX_FILES = 128
_TOP = 5
Reason = Literal[
    "TASK_SYMBOL", "LESSON_CAUSE", "CHANGED_CAUSE", "LESSON_FILE", "TEST_IMPORT", "TASK_PATH"
]


class Entry(Model):
    path: RelativePath
    symbol: Label
    line: int
    content_sha256: Digest
    reasons: tuple[Reason, ...]


class Navigation(Model):
    entries: tuple[Entry, ...]
    incomplete: bool
    scanned: int
    omitted: int


def _definitions(tree: ast.Module) -> Iterator[tuple[str, int]]:
    for obj in tree.body:
        if isinstance(obj, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            yield obj.name, obj.lineno
        if isinstance(obj, ast.ClassDef):
            for member in obj.body:
                if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef):
                    yield f"{obj.name}.{member.name}", member.lineno


def _tree(path: Path, limit: int) -> tuple[ast.Module, str, int] | None:
    try:
        if not safe_path(path).is_file() or path.stat().st_size > limit:
            return None
        with path.open("rb") as handle:
            data = handle.read(limit + 1)
        if len(data) <= limit:
            return ast.parse(data.decode("utf-8-sig")), sha(data), len(data)
    except (CairnError, OSError, UnicodeError, SyntaxError, ValueError, RecursionError):
        pass
    return None


def _imported(tree: ast.Module) -> Iterator[tuple[str, str]]:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and not node.level and node.module:
            for name in node.names:
                yield node.module.replace(".", "/") + ".py", name.name


def locate(
    root: Path,
    task: str,
    roots: tuple[str, ...],
    causes: tuple[Source, ...],
    tests: tuple[TestLocator, ...],
) -> Navigation:
    """Exact symbols and verified sources only. No similarity guesses or file contents."""
    # A qualified mention is one claim. Never infer that every method or
    # file with a matching suffix was named by the caller.
    words = {v.removeprefix("./").rstrip(".") for v in re.findall(r"[A-Za-z0-9_./-]+", task)}
    origins = {(source.path, source.symbol, source.content_sha256) for source in causes}
    anchors = {(source.path, source.symbol) for source in causes if source.symbol}
    imports: dict[str, set[str]] = {}
    partial = False
    seen: set[str] = set()
    for test in tests:
        if not test.path.endswith(".py") or test.path in seen:
            continue
        seen.add(test.path)
        if len(seen) > 16:
            partial = True
            break
        parsed = _tree(root / test.path, _MAX_PARSE)
        if not parsed or parsed[1] != test.content_sha256:
            partial = True
            continue
        for module, identifier in _imported(parsed[0]):
            imports.setdefault(module, set()).add(identifier)

    known = {source.path for source in causes}
    candidates = []
    for raw in git(root, "ls-files", "-z", "--", *roots).split(b"\0"):
        if not raw.endswith(b".py"):
            continue
        try:
            name = relative(raw.decode())
        except ValueError:
            partial = True
            continue
        if not any(name == r or name.startswith(r + "/") for r in roots):
            continue
        if name in seen or name.split("/")[-1].startswith("test_"):
            continue
        candidates.append(name)

    def mentioned(path: str) -> bool:
        return path in words or Path(path).name in words

    def imported_names(path: str) -> set[str]:
        parts = path.split("/")
        return {
            item for i in range(len(parts)) for item in imports.get("/".join(parts[i:]), set())
        }

    def order(path: str) -> tuple[bool, bool, bool, str]:
        return (
            not mentioned(path),
            path not in known,
            not imported_names(path),
            path,
        )

    ranked: list[tuple[int, Entry]] = []
    remaining = _MAX_TOTAL
    scanned = 0
    for name in sorted(candidates, key=order)[:_MAX_FILES]:
        parsed = _tree(root / name, min(remaining, _MAX_PARSE))
        if not parsed:
            continue
        tree, h, size = parsed
        remaining -= size
        scanned += 1
        symbols = imported_names(name)
        explicit_path = mentioned(name)
        modules = name.removesuffix(".py").split("/")
        prefixes = [".".join(modules[i:]) + "." for i in range(len(modules))]
        for symbol, line in _definitions(tree):
            if len(symbol) > 256:
                partial = True
                continue
            first, _, member = symbol.partition(".")
            reasons: list[Reason] = []
            qualified = symbol in words or any(p + symbol in words for p in prefixes)
            exact = qualified or bool(member and member in words)
            if exact:
                reasons.append("TASK_SYMBOL")
            if (name, symbol, h) in origins:
                reasons.append("LESSON_CAUSE")
            elif (name, symbol) in anchors:
                reasons.append("CHANGED_CAUSE")
            elif (name, None, h) in origins and not member:
                reasons.append("LESSON_FILE")
            if first in symbols and (not member or exact):
                reasons.append("TEST_IMPORT")
            if explicit_path and (not member or exact):
                reasons.append("TASK_PATH")
            if reasons:
                score = (
                    (100 if qualified else 50 if exact else 0)
                    + (32 if "LESSON_CAUSE" in reasons else 0)
                    + (24 if "CHANGED_CAUSE" in reasons else 0)
                    + (16 if "TEST_IMPORT" in reasons else 0)
                    + (8 if "TASK_PATH" in reasons else 0)
                    + (4 if "LESSON_FILE" in reasons else 0)
                )
                ranked.append(
                    (
                        -score,
                        Entry(
                            path=name,
                            symbol=symbol,
                            line=line,
                            content_sha256=h,
                            reasons=tuple(reasons),
                        ),
                    )
                )
    ranked.sort(key=lambda t: (t[0], t[1].path, t[1].line))
    return Navigation(
        entries=tuple(v for _, v in ranked[:_TOP]),
        scanned=scanned,
        incomplete=partial or scanned != len(candidates),
        omitted=max(0, len(ranked) - _TOP),
    )
