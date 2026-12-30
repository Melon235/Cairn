"""Combine textual relevance with specific, same-snapshot evidence."""

from pathlib import Path

from cairn.first_contact.manifest import Script
from cairn.first_contact.select import _EXACT, _entry, _related, select
from cairn.guided.rank import rank
from cairn.guided.words import hints
from cairn.models import MemoryRecord
from cairn_continuity.handover import Receipt, choose_prior, resume_only
from cairn_continuity.reports import (
    _CONTEXT,
    _HAN,
    _WORD,
    _combine,
    _eligible,
    change_subject,
    intent,
    subject_lines,
)

from .paths import file_query, path_view, withdrawn
from .repro import corroborate
from .symbols import Decision, definitions, requested


def _report(
    root: Path, records: list[MemoryRecord], text: str, prose: str, entries: tuple[Script, ...]
) -> Decision:
    entry, tied = _entry(root, records, prose, entries)
    if tied:
        return "AMBIGUOUS", []
    if entry:
        return "ENTRY", [entry]
    body = rank(root, records, prose, _related(prose, hints(prose)), separate_definitions=True)
    if not body:
        return "ABSENT", []
    first = body[0]
    if len(body) > 1 and first.score == body[1].score:
        equal = [v for v in body if v.score == first.score]
        if len(equal) > 3 or len({r.lines[0].partition(":")[0] for r in equal}) < len(equal):
            return "AMBIGUOUS", []
    selected = _eligible(body)
    title, sep, _ = prose.partition("\n")
    if sep and 1 < len(title) <= 256:
        heading = rank(root, records, title, hints(title), separate_definitions=True)
        if heading and (len(heading) == 1 or heading[0].score > heading[1].score):
            selected = _combine(_eligible(heading), selected)
    # A real reproduction may restore a module that missed the lexical cut.
    # A call alone cannot displace a better-grounded answer.
    evidence = corroborate(root, records, text, prose)
    if evidence is not None:
        exact, supported = evidence
        if supported:
            selected = [exact, *(r for r in selected if r.record.title != exact.record.title)]
    return "REPORT", selected


def resolve(
    root: Path,
    records: list[MemoryRecord],
    query: str,
    entries: tuple[Script, ...],
    receipt: Receipt | None,
) -> Decision:
    changed = change_subject(query)
    text = query if changed is None else changed
    lines = subject_lines(text)
    prose = "\n".join(lines)
    paths = path_view(text, prose)
    if withdrawn(prose) or withdrawn(paths):
        return "ABSENT", []
    job = intent(text)
    direct = file_query(root, records, paths)
    if direct is not None:
        return direct
    if not prose or job.excluded:
        return "ABSENT", []
    if names := requested(lines, job.names):
        return definitions(root, records, names)
    if resume_only(prose):
        if changed is not None or prose.strip() != text.strip():
            return "ABSENT", []
        return choose_prior(root, records, prose, receipt, ("ABSENT", []))
    # Also classify long prose without snake_case. Explicit lookups keep their
    # existing stricter semantics even in a multi-line task.
    narrative = (len(text.splitlines()) > 1 or _CONTEXT.search(prose)) and (
        len(_WORD.findall(prose)) >= 6 or len(_HAN.findall(prose)) >= 8
    )
    if job.report or (narrative and not _EXACT.search(prose)):
        return _report(root, records, text, prose, entries)
    now = select(root, records, prose, hints(prose), frozenset(), entries)
    if changed is not None or prose.strip() != text.strip():
        return now
    return choose_prior(root, records, query, receipt, now)
