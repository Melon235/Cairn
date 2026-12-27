"""Rank published Python locators within one current retrieval scope. Never import a file."""

import ast
import math
import re
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from ..dsh_exports import MAX_LOCATOR_BYTES, _names, locators, parse_source
from ..dsh_syntax import Locator, _definitions
from ..errors import CairnError
from ..models import MemoryRecord
from ..safety import MAX_FILE, relative, safe_path, sha
from .words import tokens

_GENERIC = frozenset(
    "command function method implementation file check current record name test value path project dsh".split()
)
_EXACT = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]*(?:\.[a-zA-Z_][a-zA-Z_0-9]*)*")


@dataclass(frozen=True)
class Signal:
    line: str
    name: frozenset[str]
    module: frozenset[str]
    context: frozenset[str]


@dataclass(frozen=True)
class Lead:
    record: MemoryRecord
    score: float
    lines: tuple[str, ...]


def _terms(node: Locator, query: frozenset[str]) -> frozenset[str]:
    # Only use identifiers as weak evidence for an existing, published declaration.
    # Never display a token found inside a definition or inspect literal values.
    found: set[str] = set()
    stack = list(ast.iter_child_nodes(node)) if not isinstance(node, ast.ClassDef) else []
    while stack:
        part = stack.pop()
        if isinstance(part, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            continue
        if isinstance(part, ast.Name):
            found.update(tokens(part.id) & query)
        elif isinstance(part, ast.arg):
            found.update(tokens(part.arg) & query)
        elif isinstance(part, ast.Attribute):
            found.update(tokens(part.attr) & query)
        stack.extend(ast.iter_child_nodes(part))
    return frozenset(found)


def _read(
    root: Path,
    records: list[MemoryRecord],
    query: frozenset[str],
    *,
    functions_only: bool = False,
) -> Iterator[tuple[MemoryRecord, list[Signal]]]:
    remaining = 12 * 1024 * 1024
    for r in records[:1024]:
        ref = r.sources[0]
        if ref.kind != "code" or not r.title.endswith(".py") or ref.path != r.title:
            continue
        limit = min(MAX_FILE, remaining)
        try:
            p = safe_path(root / relative(r.title))
            if not p.is_file() or p.stat().st_size > limit:
                continue
            with p.open("rb") as handle:
                data = handle.read(limit + 1)
        except (OSError, CairnError, ValueError):
            continue
        remaining -= len(data)
        if len(data) > limit or sha(data) != ref.content_sha256:
            continue
        tree = parse_source(data)
        if tree is None:
            continue
        module = tokens(p.stem) & query
        declarations = dict(_definitions(tree))
        bindings = _names(tree) if functions_only else None
        published = set(r.body.splitlines())
        signals = []
        for line in locators(tree, r.title):
            if line not in published or len(line.encode()) > MAX_LOCATOR_BYTES:
                continue
            symbol = line.partition(":")[0]
            if bindings is not None and (
                bindings[1]
                or bindings[0][symbol] != 1
                or not isinstance(declarations.get(line), ast.FunctionDef)
            ):
                continue
            owner, _, name = symbol.rpartition(".")
            context = _terms(declarations[line], query) if line in declarations else frozenset()
            signals.append(
                Signal(line, tokens(name) & query, module | (tokens(owner) & query), context)
            )
        if signals:
            yield r, signals


def _score(
    s: Signal,
    names: set[str],
    weights: Mapping[str, float],
    declarations: Mapping[str, float] | None = None,
) -> float:
    def total(group: frozenset[str], *, declared: bool = False) -> float:
        values = declarations if declared and declarations is not None else weights
        return sum(values[t] for t in sorted(group))

    # Multi-term agreement within one definition matters more than scattered matches
    # in a large module. Declaration and path matches beat uses in the function body.
    core = s.module | s.name
    score = (
        total(s.name, declared=True)
        + 0.90 * total(s.module - s.name, declared=True)
        + 0.35 * total(s.context - core)
    )
    if s.name and s.module - s.name:
        score += 0.45
    symbol = s.line.partition(":")[0]
    if {symbol, symbol.rpartition(".")[2]} & names:
        score += 15.0
    if "[" in s.line:
        score *= 0.64  # re-export or constant
    return score


def rank(
    root: Path,
    records: list[MemoryRecord],
    text: str,
    aliases: str,
    previous: frozenset[str] = frozenset(),
    *,
    separate_definitions: bool = False,
) -> list[Lead]:
    query = tokens(text + " " + aliases)
    # Operator-supplied code identifiers only. Translated words are never exact anchors.
    exact = {
        name
        for name in _EXACT.findall(text)
        if "_" in name or "." in name or any(c.isupper() for c in name[1:])
    }
    if not (query or exact or previous):
        return []
    records = sorted(records, key=lambda r: (r.title not in previous, r.title))
    catalog = list(_read(root, records, query))
    counts: Counter[str] = Counter()
    for _, signals in catalog:
        counts.update(set().union(*(s.name | s.module | s.context for s in signals)))

    def weight(k: str, n: int) -> float:
        return (0.55 if k in _GENERIC else 1.0) * (
            1.0 + math.log((1 + len(catalog)) / (1 + n)) * 0.5
        )

    weights = {k: weight(k, n) for k, n in counts.items()}
    # A widely used public function can still have just one definition. The
    # opt-in reader counts declaring modules independently of caller modules.
    declared = None
    if separate_definitions:
        definitions: Counter[str] = Counter()
        for _, signals in catalog:
            definitions.update(set().union(*(s.name | s.module for s in signals)))
        declared = {k: 0.5 * (weights[k] + weight(k, n)) for k, n in definitions.items()}
    results = []
    for record, signals in catalog:
        values = [(_score(s, exact, weights, declared), s.line) for s in signals]
        values.sort(key=lambda pair: -pair[0])
        best, lead = values[0]
        score = best + (6 if record.title in previous else 0)
        if score <= 0:
            continue
        lines = [lead]
        if best > 0 and len(values) > 1 and values[1][0] >= 0.72 * best:
            lines.append(values[1][1])
        results.append(Lead(record, score, tuple(lines)))
    return sorted(results, key=lambda r: (-r.score, r.record.title))
