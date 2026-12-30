"""The report-specific reranker never runs for an abstention, explicit lookup or handoff."""

import re
from pathlib import Path

from cairn.first_contact.select import _related
from cairn.guided.rank import Lead, rank
from cairn.models import MemoryRecord
from cairn_continuity.reports import _combine, _eligible, change_subject, subject_lines
from cairn_navigation.repro import _BLOCK, _HEADER

from .example import Reference, reference
from .topics import aliases, topics

_UNRELATED = re.compile(
    r"^(?:#{1,6}\s*)?(?:unrelated\s+(?:diagnostic|check|example|sample|output|log|code)\b|"
    r"[^\n]{0,30}无关(?:检查|日志|示例|代码|片段))",
    re.I,
)


def narrative(text: str) -> str:
    """Handle standalone fence captions separately from the text being ranked."""
    lines = text.splitlines()
    previous = None
    for i, line in enumerate(lines):
        value = line.strip()
        if _BLOCK.match(value) and previous is not None:
            caption = lines[previous].strip()
            if _HEADER.fullmatch(caption) or (len(caption) <= 80 and _UNRELATED.match(caption)):
                lines[previous] = ""
        if value:
            previous = i
    return "\n".join(subject_lines("\n".join(lines)))


def text_leads(root: Path, records: list[MemoryRecord], subject: str) -> list[Lead]:
    heading, separator, _ = subject.partition("\n")
    body = rank(
        root, records, subject, _related(subject, aliases(subject)), separate_definitions=True
    )
    if not body:
        return []
    chosen = _eligible(body)
    if separator and 1 < len(heading) <= 256:
        prominent = rank(root, records, heading, aliases(heading), separate_definitions=True)
        if prominent and (len(prominent) == 1 or prominent[0].score > prominent[1].score):
            chosen = _combine(_eligible(prominent), chosen)
    return chosen


def place(leads: list[Lead], example: Reference | None, title: frozenset[str]) -> list[Lead]:
    if not leads or example is None:
        return leads
    # To displace the current first choice require support from both the
    # declaration and the heading, a second distinctive term, or its own body.
    core, weak = example.declared, example.internal
    match = bool(core and (core & title or example.implementation or len(example.distinct) > 1))
    if not match and not weak and not core and not example.related_declaration:
        return leads
    target = example.lead.record.memory_id
    if not match and leads[0].record.memory_id == target:
        return leads
    out = [v for v in leads if v.record.memory_id != target]
    out.insert(0 if match else 1, example.lead)
    return out


def select_report(
    root: Path, records: list[MemoryRecord], query: str
) -> tuple[list[Lead], bool]:
    """Return leads and whether there was an independently corroborated example."""
    switched = change_subject(query)
    text = switched if switched is not None else query
    subject = narrative(text)
    head = subject.partition("\n")[0]
    leads = text_leads(root, records, subject)
    hint = reference(root, records, text, topics(subject))
    supported = bool(
        leads and hint and (hint.declared or hint.internal or hint.related_declaration)
    )
    return place(leads, hint, topics(head)), supported


def report(root: Path, records: list[MemoryRecord], query: str) -> list[Lead]:
    return select_report(root, records, query)[0]
