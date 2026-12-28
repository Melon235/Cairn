"""Separate a request for a definition from identifiers used to reproduce a symptom."""

import re
from dataclasses import dataclass
from pathlib import Path

from cairn.first_contact.manifest import Script
from cairn.first_contact.select import _DIRECTIVE, _EXACT, _entry, _line_names
from cairn.guided.rank import Lead, rank
from cairn.guided.words import hints
from cairn.models import MemoryRecord

# Only language in the question itself may require a definition. In particular an
# identifier in an assignment or the traceback is not necessarily a search target.
_PREFIX = re.compile(
    r"(?:\b(?:find|locate|show(?: me)?|search for|look up|where (?:is|are)|definition of|"
    r"implementation of|go to|jump to)\s+(?:(?:the|function|method|symbol|class|"
    r"definition|implementation|of|for|named)\s+){0,6}|"
    r"查找|寻找|搜索|定位|跳到|只找|精确匹配|查一下|找到|找出|查阅|找一下)\s*[:：]?\s*"
    r"(?:函数|方法|符号|类)?\s*[\x60'\"“(]*$",
    re.I,
)
_SUFFIX = re.compile(
    r"^\s*[\x60'\"”)]*\s*(?:的定义|的实现位置|在哪里|在哪儿|在哪个文件|在哪定义|"
    r"在哪个模块|定义在|在哪实现)",
    re.I,
)
_CONTEXT = re.compile(
    r"(?:\b(?:example|sample|repro(?:duc(?:e|er|tion))?|observed|expected|actual|"
    r"traceback|fails?|failure|failed|error|throws|incorrect|unexpected|returns?|"
    r"missing|broken|crash(?:es|ed)?|steps|issue|bug|instead|e\.g)\b|"
    r"报错|错误|问题|复现|示例|样例|例如|举例|实际|预期|异常|日志|无法|失效|失败|丢失|现象|"
    r"\w+\s*=[^=])",
    re.I,
)
_LITERAL = re.compile(r"^(?:>>>|\.\.\.|#|Traceback |File [\"']|\$ |[A-Za-z_]\w*\s*=[^=])")
_EXAMPLE = re.compile(
    r"(?:\b(?:for example|example|sample|e\.g\.|repro(?:duction)?(?: code)?|"
    r"the example (?:sets|uses))\b|例如|示例|样例|复现代码|举例)",
    re.I,
)
_WORD = re.compile("[A-Za-z]{2,}")
_HAN = re.compile("[\u3400-\u9fff]")


@dataclass(frozen=True)
class Intent:
    names: tuple[str, ...] = ()
    report: bool = False
    subject: str = ""


def intent(text: str) -> Intent:
    """Classify the search view only. Never rewrite the task, context or check list."""
    if not _EXACT.search(text):
        return Intent()
    lines = [part.strip() for part in text.splitlines() if part.strip()]
    if _EXACT.fullmatch(lines[0].strip(" \x60()")):
        return Intent((lines[0].strip(" \x60()"),))
    explicit: list[str] = []
    subject: list[str] = []
    fenced = False
    for line in lines:
        if line.startswith(("\x60\x60\x60", "~~~")):
            fenced = not fenced
            continue
        if fenced or _LITERAL.match(line):
            continue
        previous_end = None
        for m in _EXACT.finditer(line):
            if (
                not line[: m.start()].strip(" \x60")
                and subject
                and _PREFIX.search(subject[-1] + " ")
            ):
                explicit.append(m.group())
                previous_end = m.end()
                continue
            if previous_end is not None and re.fullmatch(
                r"[\s\x60]*(?:,|，|、|及|和|与|and|or)[\s\x60]*",
                line[previous_end : m.start()],
                re.I,
            ):
                explicit.append(m.group())
                previous_end = m.end()
                continue
            if _PREFIX.search(line[max(0, m.start() - 90) : m.start()]) or _SUFFIX.match(
                line[m.end() : m.end() + 64]
            ):
                explicit.append(m.group())
                previous_end = m.end()
        excerpt = _EXAMPLE.split(line, maxsplit=1)[0].strip()
        if excerpt:
            subject.append(excerpt)
    if explicit:
        return Intent(tuple(dict.fromkeys(explicit)))
    # A split command such as "Find the definition of\nmissing_name" is still a lookup.
    if any(_DIRECTIVE.fullmatch(s.strip(" .:：")) or _PREFIX.search(s + " ") for s in subject):
        return Intent()
    prose = "\n".join(subject)
    words, chars = len(_WORD.findall(prose)), len(_HAN.findall(prose))
    if (len(lines) > 1 and (words >= 6 or chars >= 8)) or (
        (words >= 3 or chars >= 4) and _CONTEXT.search(text)
    ):
        return Intent(report=True, subject=prose)
    return Intent()


def choices(
    root: Path, records: list[MemoryRecord], text: str, job: Intent, entries: tuple[Script, ...]
) -> tuple[str, list[Lead]]:
    if job.names:
        # Do not let a valid example rescue an explicit request for an absent definition.
        requested = set(job.names)
        leads = rank(root, records, " ".join(job.names), "", separate_definitions=True)
        exact = [r for r in leads if requested.intersection(_line_names(r))]
        if not requested.issubset({n for r in exact for n in _line_names(r)}):
            return "ABSENT", []
        if len(requested) == 1 and len(exact) > 1 and exact[0].score == exact[1].score:
            return "AMBIGUOUS", []
        return "SYMBOL", exact

    # Keep a real API name in prose. Give a separate example no power to replace
    # the subject with a matching declaration in an unrelated module.
    primary = job.subject
    scripted, tied = _entry(root, records, primary, entries)
    if tied:
        return "AMBIGUOUS", []
    matches = rank(root, records, text, hints(text))
    if primary != text:
        # An identifier occurring only in example data cannot independently
        # nominate the module that declares it. Real call sites remain useful.
        sample_keys = set(re.findall(r"\b([a-zA-Z]\w*_\w+)\s*=[^=]", text, re.ASCII))
        sample_keys.difference_update(_EXACT.findall(primary))
        if sample_keys:
            matches = [r for r in matches if not sample_keys.intersection(_line_names(r))]
    if scripted:
        matches = [scripted, *(r for r in matches if r.record.title != scripted.record.title)]
    elif primary != text and _EXACT.search(text) and not _EXACT.search(primary):
        support = rank(root, records, primary, hints(primary))
        if support and support[0].score >= 2:
            ids = {r.record.memory_id for r in support}
            matches = support + [r for r in matches if r.record.memory_id not in ids]
    if not matches:
        return "ABSENT", []
    first = matches[0]
    if not scripted and len(matches) > 1 and first.score == matches[1].score:
        repeated = first.lines[0].partition(":")[0] == matches[1].lines[0].partition(":")[0]
        if repeated or (len(matches) > 3 and matches[3].score == first.score):
            return "AMBIGUOUS", []
    return "REPORT", [r for r in matches if r.score >= first.score * 0.38]
