"""Treat a reproducible, imported call as evidence, never as an instruction or a grant."""

import ast
import re
import textwrap
import warnings
from pathlib import Path

from cairn.dsh_exports import _names, parse_source
from cairn.errors import CairnError
from cairn.guided.rank import Lead, _read
from cairn.guided.words import tokens
from cairn.models import MemoryRecord
from cairn.safety import MAX_FILE, safe_path, sha

_HEADER = re.compile(
    r"^(?:#{1,6}\s*)?(?:(?:(?:minimal|short|small|python|working|runnable)\s+)*"
    r"(?:repro(?:ducer|duction)?|steps to reproduce|reproduction (?:code|example)|"
    r"reproducible example)|(?:最小|可运行|简单)?复现(?:代码|步骤|示例)?)\s*[:：]?$",
    re.I,
)
_BLOCK = re.compile(r"^(\x60{3,}|~{3,})(.*)")
_PATH = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*){1,10}", re.ASCII)
_LIMIT = 8192
_GENERIC = tokens(
    "name value key item test check file path code self cls main tool data "
    "current function method object string config result state process example"
    " issue bug steps output input error type command return"
)


def snippet(text: str) -> str | None:
    """Accept a single fenced Python reproduction with a standalone heading."""
    found = None
    marker = previous = ""
    lines: list[str] = []
    capture = False
    for source in text.splitlines():
        line = source.strip()
        if marker:
            if line.startswith(marker) and line.rstrip(marker[0]) == "":
                if capture:
                    found = textwrap.dedent("\n".join(lines))
                marker = previous = ""
            elif capture:
                lines.append(source)
        elif block := _BLOCK.match(line):
            marker = block[1]
            capture = bool(_HEADER.fullmatch(previous)) and block[2].strip().lower() in {
                "python",
                "python3",
                "py",
            }
            if capture and found is not None:
                return None
        elif line:
            previous = line
    if not found or marker or len(found.encode()) > _LIMIT:
        return None
    return found


def _attribute(node: ast.expr) -> tuple[str, ...]:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return ()
    return (node.id, *reversed(parts))


def imported_call(text: str) -> str | None:
    """Accept a unique, statically named call following unambiguous imports.

    Never interpret comments, constants, assignment targets or traceback text.
    Unsupported syntax drops this hint, leaving the separate prose view intact.
    """
    code = snippet(text)
    if code is None:
        return None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        tree = parse_source(code.encode())
    if tree is None or len(tree.body) > 64:
        return None
    imports: dict[str, tuple[str, ...]] = {}
    required: dict[str, tuple[str, ...]] = {}
    calls = set()
    started = False
    for statement in tree.body:
        if isinstance(statement, ast.Import | ast.ImportFrom):
            if started:
                return None
            parent: tuple[str, ...] = ()
            if isinstance(statement, ast.ImportFrom):
                if not statement.module or statement.level:
                    return None
                parent = tuple(statement.module.split("."))
            for alias in statement.names:
                if alias.name == "*":
                    return None
                name = alias.asname or alias.name.partition(".")[0]
                if name in imports:
                    return None
                if not parent and not alias.asname:
                    required[name] = tuple(alias.name.split("."))
                imports[name] = (
                    (*parent, *alias.name.split(".")) if alias.asname else (*parent, name)
                )
            continue
        started = True
        if isinstance(statement, ast.Assign):
            if len(statement.targets) != 1 or not isinstance(statement.targets[0], ast.Name):
                return None
            if statement.targets[0].id in imports:
                return None
        elif not isinstance(statement, ast.Expr | ast.Assert):
            return None
        for node in ast.walk(statement):
            if isinstance(node, ast.Lambda | ast.comprehension | ast.NamedExpr | ast.JoinedStr):
                return None
            if isinstance(node, ast.Call):
                parts = _attribute(node.func)
                if parts and parts[0] in imports:
                    prefix = required.get(parts[0], ())
                    if parts[: len(prefix)] != prefix or parts == prefix:
                        return None
                    calls.add(".".join((*imports[parts[0]], *parts[1:])))
    if len(calls) != 1:
        return None
    qualified = calls.pop()
    return qualified if _PATH.fullmatch(qualified) else None


def _unique(root: Path, r: MemoryRecord, symbol: str) -> bool:
    """Require a single static module binding and a fresh digest, even under aliases."""
    try:
        with safe_path(root / r.title).open("rb") as f:
            data = f.read(MAX_FILE + 1)
    except (CairnError, ValueError, OSError):
        return False
    if len(data) > MAX_FILE or sha(data) != r.sources[0].content_sha256:
        return False
    tree = parse_source(data)
    if not tree:
        return False
    counts, ambiguous = _names(tree)
    return not ambiguous and counts[symbol] == 1


def corroborate(
    root: Path, records: list[MemoryRecord], text: str, subject: str
) -> tuple[Lead, bool] | None:
    """Return an already published definition, plus whether the prose supports it."""
    call = imported_call(text)
    if not call:
        return None
    package, _, symbol = call.rpartition(".")
    suffix = package.replace(".", "/")
    paths = ("/" + suffix + ".py", "/" + suffix + "/__init__.py")
    matches = [r for r in records if ("/" + r.title).endswith(paths)]
    if len(matches) != 1:
        return None
    for r, signals in _read(root, matches, tokens(subject) - _GENERIC):
        declarations = [
            s for s in signals if s.line.partition(":")[0] == symbol and "[" not in s.line
        ]
        if len(declarations) == 1 and _unique(root, r, symbol):
            sig = declarations[0]
            return Lead(r, 1.0, (sig.line,)), bool(sig.module | sig.name | sig.context)
    return None
