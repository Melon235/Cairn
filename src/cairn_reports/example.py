"""Cross-check a static call against one published function, class, or class member."""

import ast
import warnings
from dataclasses import dataclass
from pathlib import Path

from cairn.dsh_exports import _names, bindings, parse_source
from cairn.dsh_syntax import _definitions
from cairn.errors import CairnError
from cairn.guided.rank import Lead, Signal, _read
from cairn.guided.words import tokens
from cairn.models import MemoryRecord
from cairn.safety import MAX_FILE, relative, safe_path, sha
from cairn_navigation.repro import _attribute, imported_call, snippet


@dataclass(frozen=True)
class Reference:
    lead: Lead
    declared: frozenset[str]
    internal: frozenset[str]
    distinct: frozenset[str]
    implementation: frozenset[str]
    related_declaration: bool


def _local(records: list[MemoryRecord], call: str) -> tuple[MemoryRecord, str] | None:
    """Prefer an exact module interpretation. Do not fall through on collision."""
    parts = call.split(".")
    # A dotted suffix may denote either the module itself or a class within
    # its parent module. An importable child must not be guessed to be a class.
    for depth in (1, 2):
        if len(parts) <= depth:
            break
        module = "/" + "/".join(parts[:-depth])
        endings = (module + ".py", module + "/__init__.py")
        group = [r for r in records if ("/" + r.title).endswith(endings)]
        if group:
            if len(group) != 1:
                return None
            return group[0], ".".join(parts[-depth:])
    return None


def _snapshot(root: Path, record: MemoryRecord) -> ast.Module | None:
    if (
        not record.sources
        or record.sources[0].kind != "code"
        or record.sources[0].path != record.title
    ):
        return None
    try:
        with safe_path(root / relative(record.title)).open("rb") as f:
            source = f.read(MAX_FILE + 1)
    except (ValueError, OSError, CairnError):
        return None
    if len(source) > MAX_FILE or sha(source) != record.sources[0].content_sha256:
        return None
    return parse_source(source)


def _export(
    root: Path, records: list[MemoryRecord], record: MemoryRecord, call: str, symbol: str
) -> tuple[MemoryRecord, str] | None:
    """Follow one explicit, published reexport down the same package tree."""
    if "." in symbol or not record.title.endswith("/__init__.py"):
        return None
    tree = _snapshot(root, record)
    if tree is None:
        return None
    names = [
        v
        for v in bindings(tree, record.title)
        if v.name == symbol and v.origin and v.encode() in record.body.splitlines()
    ]
    if len(names) != 1 or not names[0].origin:
        return None
    origin = names[0].origin
    package = call.rpartition(".")[0]
    if origin.startswith(".") and not origin.startswith(".."):
        origin = package + origin
    if not origin.startswith(package + "."):
        return None
    relative_name = origin[len(package) + 1 :]
    module, sep, name = relative_name.rpartition(".")
    if not sep or not all(p.isidentifier() for p in relative_name.split(".")):
        return None
    # Do not resolve a guessed suffix in a different root or take a second hop.
    stem = str(Path(record.title).parent.joinpath(*module.split(".")))
    hits = [r for r in records if r.title in (stem + ".py", stem + "/__init__.py")]
    if len(hits) != 1:
        return None
    return hits[0], name


def _declaration(root: Path, record: MemoryRecord, symbol: str, line: str) -> bool:
    """Ignore secondary bindings, inherited attributes and dynamic origins."""
    tree = _snapshot(root, record)
    if tree is None:
        return False
    counts, uncertain = _names(tree)
    owner, _, member = symbol.partition(".")
    if uncertain or counts[owner] != 1:
        return False
    definition = dict(_definitions(tree)).get(line)
    if not definition:
        return False
    if not member:
        return True
    parents = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner]
    if len(parents) != 1 or definition not in parents[0].body:
        return False
    counts, uncertain = _names(ast.Module(body=parents[0].body, type_ignores=[]))
    return not uncertain and counts[member] == 1


def _usage(text: str, call: str) -> tuple[set[str], set[str]] | None:
    """Find simple constructor assignments after imported_call has checked the grammar."""
    code = snippet(text)
    if code is None:
        return None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        tree = parse_source(code.encode())
    if tree is None:
        return None
    modules: set[str] = set()
    receivers: set[str] = set()
    members: set[str] = set()
    exported: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            if not node.module:
                return None
            modules.add(node.module)
            for alias in node.names:
                exported[alias.asname or alias.name] = node.module + "." + alias.name
            continue
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name)
                key = alias.asname or alias.name.partition(".")[0]
                exported[key] = alias.name if alias.asname else key
            continue
        for expr in ast.walk(node):
            if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute):
                who = expr.func.value
                if isinstance(who, ast.Name) and who.id in receivers:
                    members.add(expr.func.attr)
        if isinstance(node, ast.Assign):
            target = node.targets[0]
            if not isinstance(target, ast.Name):
                return None
            receivers.discard(target.id)
            if isinstance(node.value, ast.Call):
                bits = _attribute(node.value.func)
                if (
                    bits
                    and bits[0] in exported
                    and ".".join((exported[bits[0]], *bits[1:])) == call
                ):
                    receivers.add(target.id)
    return modules, members


def _terms(signals: list[Signal], chosen: Signal, methods: set[str]) -> frozenset[str]:
    # A receiver's method name is weak corroboration only. Never publish a
    # runtime dispatch guess or aggregate the entire class as if it were used.
    related = chosen.context
    symbol = chosen.line.partition(":")[0]
    relevant = {symbol + "." + m for m in methods}
    for value in signals:
        if value.line.partition(":")[0] in relevant and "[" not in value.line:
            related |= value.name | value.context
    return related


def reference(
    root: Path, records: list[MemoryRecord], text: str, terms: frozenset[str]
) -> Reference | None:
    call = imported_call(text)
    if not call or (where := _local(records, call)) is None:
        return None
    record, symbol = where
    usage = _usage(text, call)
    if not usage:
        return None
    imports, methods = usage
    if call in imports or ("." in symbol and call.rpartition(".")[0] in imports):
        return None
    # Any package alias must be attested by its own file in this same scope.
    imported = _export(root, records, record, call, symbol)
    if imported is not None:
        record, symbol = imported
    for row, signals in _read(root, [record], terms):
        declared = [
            s for s in signals if s.line.partition(":")[0] == symbol and "[" not in s.line
        ]
        if len(declared) != 1:
            return None
        chosen = declared[0]
        if not _declaration(root, row, symbol, chosen.line):
            return None
        # The module portion is evidence only when the file is itself the
        # declared origin. Never emit an import, an argument or a source value.
        core = (tokens(symbol) | tokens(Path(row.title).stem)) & terms
        # Terms shared by competing public declarations cannot decide a tie alone.
        distinct = core
        for peer in records:
            if not distinct:
                break
            if peer.memory_id == row.memory_id:
                continue
            distinct -= tokens(Path(peer.title).stem)
            for line in peer.body.splitlines():
                if ":" in line and "[" not in line:
                    distinct -= tokens(line.partition(":")[0])
        return Reference(
            Lead(row, 1.0, (chosen.line,)),
            core,
            _terms(signals, chosen, methods) - core,
            distinct,
            chosen.context - core,
            any(
                s.name
                and s.line != chosen.line
                and "[" not in s.line
                and not s.line.startswith(symbol + ".")
                for s in signals
            ),
        )
    return None
