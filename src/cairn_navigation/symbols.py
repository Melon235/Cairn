"""Distinguish an explicit missing identifier from a weak lexical match."""

import re
from pathlib import Path

from cairn.guided.rank import Lead, _read
from cairn.models import MemoryRecord
from cairn_continuity.reports import _SUFFIX, _asks

Decision = tuple[str, list[Lead]]

_NAME = re.compile(r"(?<!\w)[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?!\w)", re.ASCII)


def requested(lines: list[str], explicit: tuple[str, ...]) -> tuple[str, ...]:
    names: list[str] = []
    for line in lines:
        for match in _NAME.finditer(line):
            name = match[0]
            before, after = line[: match.start()], line[match.end() :]
            if not (_asks(before, len(lines) > 1) or _SUFFIX.match(after[:64])):
                continue
            if (
                "." in name
                or any(c.isupper() for c in name[1:])
                or (before.endswith("\x60") and after.startswith("\x60"))
                or after.startswith("()")
                or name in explicit
            ):
                names.append(name)
    parts = {p for name in names for p in name.split(".")}
    return tuple(dict.fromkeys([*names, *(x for x in explicit if x not in parts)]))


def _matches(title: str, symbol: str, target: str) -> bool:
    if "." not in target:
        return symbol.rpartition(".")[2] == target
    if target == symbol:
        return True
    module = title.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
    return ("." + module + "." + symbol).endswith("." + target)


def definitions(root: Path, records: list[MemoryRecord], names: tuple[str, ...]) -> Decision:
    if len(names) > 8:
        return "ABSENT", []
    found: dict[str, list[Lead]] = {n: [] for n in names}
    for r, signals in _read(root, records, frozenset()):
        for sig in signals:
            if "[" in sig.line:
                continue
            for name in names:
                if _matches(r.title, sig.line.partition(":")[0], name):
                    found[name].append(Lead(r, 1.0, (sig.line,)))
    if any(not v for v in found.values()):
        return "ABSENT", []
    if any(len(v) != 1 for v in found.values()):
        return "AMBIGUOUS", []
    by_path: dict[str, Lead] = {}
    for (lead,) in found.values():
        path = lead.record.title
        if path in by_path:
            lines = tuple(dict.fromkeys(by_path[path].lines + lead.lines))
            if len(lines) > 2:
                return "AMBIGUOUS", []
            lead = Lead(lead.record, 1.0, lines)
        by_path[path] = lead
    return "SYMBOL", list(by_path.values())
