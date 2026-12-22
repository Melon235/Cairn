"""One hop from an explicitly named API to an imported, directly called name.

These are static navigation hints, never inferred runtime edges or new facts.
Only use locators that exist in the selected, hash-matched history.
"""

import ast
import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from .dsh_syntax import _definitions
from .entrypoints import _tree
from .errors import CairnError
from .models import MemoryRecord
from .safety import safe_path, sha

_USAGE = re.compile(
    r"\b(?:callers?|consumers?|downstream|usages?|call\s*sites?|migrate|migration|"
    r"used by|uses of|across)\b|调用方|调用点|下游|使用方|用法|迁移|消费者",
    re.I,
)
_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)


@dataclass(frozen=True)
class Call:
    locator: str
    target: str
    line: int


def _paths(source: str, module: str, level: int) -> set[str]:
    absolute = module.split(".") if module else []
    if level:
        base = source.split("/")[:-level]
        if not base:
            return set()
        absolute = base + absolute
    path = "/".join(absolute)
    stems = {path} if level else {path, "src/" + path}
    return {s + suffix for s in stems for suffix in (".py", "/__init__.py")}


def _calls(node: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.Call]:
    # Skip class/function definitions nested inside this locator. A call
    # there belongs to another scope, as do defaults and decorators.
    stack: list[ast.AST] = list(reversed(node.body))
    while stack:
        part = stack.pop()
        if isinstance(part, (*_FUNCTION, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(part, ast.Call):
            yield part
        stack.extend(reversed(list(ast.iter_child_nodes(part))))


def _uses(tree: ast.Module, record: MemoryRecord, origins: dict[str, str]) -> Call | None:
    # Resolve direct names and module aliases, never arbitrary receiver methods.
    # Each binding maps the remaining dotted suffix to one verified declaration.
    aliases: dict[str, tuple[dict[str, str], ast.alias]] = {}
    for statement in tree.body:
        if not isinstance(statement, (ast.Import, ast.ImportFrom)):
            continue
        for name in statement.names:
            if name.name == "*":
                return None
            suffixes: dict[str, str] = {}
            if isinstance(statement, ast.ImportFrom):
                module = statement.module or ""
                if origins.get(name.name) in _paths(record.title, module, statement.level):
                    suffixes[""] = name.name
                child = f"{module}.{name.name}" if module else name.name
                paths = _paths(record.title, child, statement.level)
                prefix = ""
            else:
                paths = _paths(record.title, name.name, 0)
                prefix = "" if name.asname else name.name.partition(".")[2]
            for symbol, path in origins.items():
                if path in paths:
                    suffixes[f"{prefix}.{symbol}" if prefix else symbol] = symbol
            if suffixes:
                aliases[name.asname or name.name.split(".")[0]] = suffixes, name
    if not aliases:
        return None
    # Conservatively exclude shadowed local names, including parameters.
    for part in ast.walk(tree):
        if isinstance(part, ast.ExceptHandler) and part.name:
            aliases.pop(part.name, None)
        if isinstance(part, ast.arg):
            aliases.pop(part.arg, None)
        if isinstance(part, ast.Name) and not isinstance(part.ctx, ast.Load):
            aliases.pop(part.id, None)
        if isinstance(part, (*_FUNCTION, ast.ClassDef)):
            aliases.pop(part.name, None)
        if isinstance(part, ast.alias):
            alias = part.asname or part.name.split(".")[0]
            if alias in aliases and part is not aliases[alias][1]:
                del aliases[alias]
    locators = set(record.body.splitlines())
    for locator, node in _definitions(tree):
        if not isinstance(node, _FUNCTION) or locator not in locators:
            continue
        for call in _calls(node):
            current = call.func
            attrs = []
            while isinstance(current, ast.Attribute):
                attrs.append(current.attr)
                current = current.value
            if isinstance(current, ast.Name) and current.id in aliases:
                target = aliases[current.id][0].get(".".join(reversed(attrs)))
                if target:
                    return Call(locator, target, call.lineno)
    return None


def consumers(
    query: str,
    root: Path | None,
    sources: dict[int, MemoryRecord],
    terms: set[str],
    order: list[int],
) -> dict[int, Call]:
    """Bound the definition checks, bytes, file count and additions independently."""
    if root is None or not _USAGE.search(query) or not terms:
        return {}
    definitions: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for i, item in sources.items():
        for line in item.body.splitlines():
            name, _, number = line.partition(":")
            if name in terms and number.isdecimal():
                definitions[name].append((i, number))
    origins = {}
    for name in sorted(n for n, matches in definitions.items() if len(matches) == 1)[:8]:
        (i, number) = definitions[name][0]
        source = sources[i]
        parsed = _tree(root / source.title, 256 * 1024)
        if not parsed or parsed[1] != source.sources[0].content_sha256:
            continue
        if any(
            isinstance(node, (*_FUNCTION, ast.ClassDef))
            and node.name == name
            and str(node.lineno) == number
            for node in parsed[0].body
        ):
            origins[name] = source.title
    if not origins:
        return {}
    names = tuple(name.encode() for name in origins)
    remaining = 12 * 1024 * 1024
    found: dict[int, Call] = {}
    ordered = list(dict.fromkeys([*(i for i in order if i in sources), *sources]))
    for i in ordered[:1024]:
        if remaining <= 0 or len(found) == 3:
            break
        record = sources[i]
        if record.title in origins.values():
            continue
        try:
            path = safe_path(root / record.title)
            limit = min(remaining, 256 * 1024)
            if not path.is_file() or path.stat().st_size > limit:
                continue
            with path.open("rb") as stream:
                raw = stream.read(limit + 1)
            remaining -= len(raw)
            if len(raw) > limit or b"import" not in raw or not any(n in raw for n in names):
                continue
            if sha(raw) != record.sources[0].content_sha256:
                continue
            tree = ast.parse(raw.decode("utf-8-sig"))
            if use := _uses(tree, record, origins):
                found[i] = use
        except (CairnError, OSError, SyntaxError, UnicodeError, ValueError, RecursionError):
            continue
    return found
