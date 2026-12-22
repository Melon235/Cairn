"""Query-time Python syntax signals for already selected versioned sources.

Never import project code or emit newly discovered strings. A vote belongs to an
existing, hash-matched locator, not an unverified path from a query or a comment.
"""

import ast
import re
from collections.abc import Iterator
from pathlib import Path

from .entrypoints import _tree
from .models import MemoryRecord

_MAX_FILES = 1024
_MAX_BYTES = 12 * 1024 * 1024
_MAX_FILE = 256 * 1024
_SYNTAX = {
    ast.AsyncFunctionDef: "async asynchronous coroutine",
    ast.Await: "async asynchronous await",
    ast.AsyncFor: "async asynchronous iteration iterator iterable loop",
    ast.AsyncWith: "async asynchronous context manager",
    ast.With: "context manager",
    ast.For: "iteration iterator iterable loop",
    ast.Yield: "yield generator",
    ast.YieldFrom: "yield generator",
    ast.GeneratorExp: "generator expression",
    ast.ExceptHandler: "except exception handler",
    ast.Raise: "raise exception",
    ast.Try: "try exception",
    ast.Match: "match pattern",
    ast.Lambda: "lambda",
}
_TERMS = {k: frozenset(v.split()) for k, v in _SYNTAX.items()}
_ACTIVE = frozenset().union(*_TERMS.values())
_DECL = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
Locator = ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef


def _definitions(tree: ast.Module) -> Iterator[tuple[str, Locator]]:
    for node in tree.body:
        if isinstance(node, _DECL):
            yield f"{node.name}:{node.lineno}", node
        if isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, _DECL):
                    yield f"{node.name}.{child.name}:{child.lineno}", child


_ASYNC = {"async", "asynchronous"}
_ITERATION = _TERMS[ast.For]
_GENERATOR = _TERMS[ast.Yield]
_MANAGER = _TERMS[ast.With]
_ASYNC_OPERATIONS = _ITERATION | _GENERATOR | _MANAGER
Votes = dict[str, tuple[float, ...]]


def votes(node: Locator, groups: tuple[frozenset[str], ...]) -> tuple[float, ...]:
    """Require real syntax within one definition before crediting matching names."""
    structural: set[str] = set()
    identifiers: set[str] = set()
    asynchronous: set[str] = set()
    stack: list[ast.AST] = [node]
    while stack:
        part = stack.pop()
        structural.update(_TERMS.get(type(part), ()))
        if isinstance(part, ast.comprehension):
            structural.update(_TERMS[ast.AsyncFor if part.is_async else ast.For])
        if isinstance(part, ast.AsyncFor) or (
            isinstance(part, ast.comprehension) and part.is_async
        ):
            asynchronous.update(_ITERATION)
        if isinstance(part, ast.AsyncWith):
            asynchronous.update(_MANAGER)
        if isinstance(part, ast.Yield) and isinstance(node, ast.AsyncFunctionDef):
            asynchronous.update(_GENERATOR)
        if isinstance(part, ast.GeneratorExp) and any(c.is_async for c in part.generators):
            asynchronous.add("generator")
        if isinstance(part, ast.Try) and part.finalbody:
            structural.add("finally")
        if isinstance(part, ast.Name | ast.Attribute | ast.arg):
            if isinstance(part, ast.Name):
                token = part.id
            elif isinstance(part, ast.Attribute):
                token = part.attr
            else:
                token = part.arg
            identifiers.update(re.findall(r"[a-z0-9]+", token.casefold()))
        if isinstance(part, ast.Lambda):
            continue
        for child in ast.iter_child_nodes(part):
            if not isinstance(child, _DECL):
                stack.append(child)

    def weight(group: frozenset[str]) -> float:
        if not group & structural:
            return 0.0
        matched = group & (structural | identifiers)
        if group & _ASYNC:
            if not structural & _ASYNC:
                return 0.0
            # A coroutine looping over a list with an ordinary for statement
            # does not implement async iteration. Likewise for with and yield.
            if group & _ASYNC_OPERATIONS and not group & asynchronous:
                return 0.0
            matched = matched - (_ASYNC_OPERATIONS - asynchronous)
        return 7.0 * len(matched) if len(matched) >= 2 else 0.0

    return tuple(weight(group) for group in groups)


def syntax(
    root: Path | None, records: list[MemoryRecord], groups: tuple[frozenset[str], ...]
) -> dict[str, Votes]:
    wanted = set().union(*groups)
    out: dict[str, Votes] = {}
    if root is None or not wanted.intersection(_ACTIVE | {"finally"}):
        return out
    remaining = _MAX_BYTES
    for record in records[:_MAX_FILES]:
        if remaining <= 0:
            break
        if not record.title.endswith(".py"):
            continue
        parsed = _tree(root / record.title, min(_MAX_FILE, remaining))
        if not parsed:
            continue
        tree, checksum, size = parsed
        remaining -= size
        if checksum != record.sources[0].content_sha256:
            continue
        locators = set(record.body.splitlines())
        matches = {
            loc: weights
            for loc, node in _definitions(tree)
            if loc in locators and any(weights := votes(node, groups))
        }
        if matches:
            out[record.memory_id] = matches
    return out
