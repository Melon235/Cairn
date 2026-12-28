"""Separate a request for a definition from identifiers used to reproduce a symptom."""

import re
from dataclasses import dataclass
from fractions import Fraction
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
_LITERAL = re.compile(r"^(?:>|\.\.\.|#|Traceback |File [\"']|\$ |[A-Za-z_]\w*\s*=[^=])")
_FENCE = re.compile(r"^(\x60{3,}|~{3,})")
_QUOTED = re.compile(r"\x60[^\x60]+\x60|“[^”]+”|\"[^\"]+\"|(?<!\w)'[^']+'")
_CLAUSE = re.compile(
    r"(?<=[。！？;；])|(?<!e\.g\.)(?<=[.!?])(?=\s)",
    re.I,
)
_EXCERPT = re.compile(
    r"(?:\b(?:for example|example|sample|repro(?:duction)?(?: code)?|the example (?:sets|uses))\b|"
    r"\be\.g\.|\b(?:trace(?: output)?|logs?|output)\s*[:：]|"
    r"例如|示例|样例|复现代码|举例|(?:错误)?日志\s*[:：])",
    re.I,
)
_NEGATED = re.compile(
    r"\b(?:do not|don't|never|no need to|avoid)\s+(?=find|look up|locate|show|search|jump)|"
    r"(?:请)?(?:不要|勿|不用|不必)(?=找|查|搜|定位|跳)",
    re.I,
)
_RESUME = re.compile(
    r"(?:[,，]|\bbut\b|而是)\s*(?=(?:please )?(?:find|show|locate|look up|where|search)\b|请|查找|定位)",
    re.I,
)


# Only an explicit opening directive is a boundary. Preserve identifiers such
# as new_topic, quoted commands and the words in "new topic creation fails".
_CHANGE = re.compile(
    r"^\s*(?:#{1,6}[ \t]+)?(?:"
    r"(?:(?:please[ \t]+)?(?:new (?:topic|task|subject)|different task|unrelated|"
    r"change of subject)|(?:请)?(?:新话题|新任务|换个话题|换个任务|与之前无关))"
    r"(?=[ \t]*(?:$|\n|[:：,，;；。！？—]|[.!?-](?:\s|$)))"
    r"|(?:please[ \t]+)?switch to(?=\s|[:：]|$)"
    r"|(?:请)?(?:切换到|改做)"
    r")[ \t]*(?:[:：,，;；。！？—.!?-])?\s*",
    re.I,
)


def change_subject(query: str) -> str | None:
    """Return the new topic or None if there is no explicit leading switch."""
    marker = _CHANGE.match(query)
    return query[marker.end() :] if marker else None


def _unquote(match: re.Match[str]) -> str:
    value = match.group()
    # Preserve a quoted name such as Find `send_invoice`, not a quoted instruction.
    name = _EXACT.search(value)
    if name and (_DIRECTIVE.search(value) or _PREFIX.search(value[: name.start()])):
        # Keep the position occupied. A line containing a quotation is not
        # an empty example heading for the next line.
        return " … "
    return value


def subject_lines(text: str) -> list[str]:
    """Remove quoted commands, examples and code from the ranking and topic views."""
    kept: list[str] = []
    fence = ""
    next_example = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            next_example = False
            continue
        block = _FENCE.match(line)
        if fence:
            if block and line.startswith(fence) and block.end() == len(line):
                fence = ""
            continue
        if block:
            fence = block[1]
            next_example = False
            continue
        if re.match(r"^#{2,6}\s", line):
            line = line.lstrip("# ")
            next_example = False
        if next_example or _LITERAL.match(line):
            next_example = False
            continue
        parts = []
        for clause in _CLAUSE.split(_QUOTED.sub(_unquote, line)):
            next_example = False
            marker = _EXCERPT.search(clause)
            if marker:
                next_example = not clause[: marker.start()].strip() and clause[
                    marker.end() :
                ].strip() in {"", ":", "："}
                clause = clause[: marker.start()]
            while (negative := _NEGATED.search(clause)) is not None:
                rest = _RESUME.search(clause, negative.end())
                clause = clause[: negative.start()] + (
                    " " + clause[rest.end() :] if rest else ""
                )
            if clause.strip():
                parts.append(clause.strip())
        if parts:
            kept.append(" ".join(parts))
    return kept


_WORD = re.compile("[A-Za-z]{2,}")
_HAN = re.compile("[\u3400-\u9fff]")


@dataclass(frozen=True)
class Intent:
    names: tuple[str, ...] = ()
    report: bool = False
    subject: str = ""
    excluded: bool = False


_SUBJECT = re.compile(
    r"\b(?:i|we)(?:\s+(?:often|always|still|usually|sometimes|also|now))?\s+$", re.I
)
_QUESTION = re.compile(
    r"\b(?:how|where|when|why|can|could|did|do|might|would|should|will|may|must|shall|"
    r"(?:can|won|wouldn|shouldn|couldn|didn|don)['’]t)\s+$",
    re.I,
)
_SPEAKER = re.compile(r"(?:^|[，。！？；：、,\s])我们?(?:在|正在|曾经|已经|尝试|仍在)?\s*$")


def _asks(prefix: str, report: bool) -> bool:
    """In a report, 'I find' can introduce an observation. Keep 'where can I find'."""
    match = _PREFIX.search(prefix, max(0, len(prefix) - 90))
    if not match or not report:
        return bool(match)
    verb = match[0].casefold()
    context = prefix[max(0, match.start() - 128) : match.start()]
    if verb.startswith("find") and (speaker := _SUBJECT.search(context)) is not None:
        return bool(_QUESTION.search(context[: speaker.start()]))
    if verb.startswith(("找到", "查找", "定位")) and _SPEAKER.search(context):
        return False
    return True


def intent(text: str) -> Intent:
    """Classify the search view only. Never rewrite the task, context or check list."""
    if not _EXACT.search(text):
        return Intent()
    lines = subject_lines(text)
    prose = "\n".join(lines)
    fallback = Intent(excluded=bool(set(_EXACT.findall(text)) - set(_EXACT.findall(prose))))
    words, chars = len(_WORD.findall(prose)), len(_HAN.findall(prose))
    report = (len(text.splitlines()) > 1 and (words >= 6 or chars >= 8)) or (
        (words >= 3 or chars >= 4) and bool(_CONTEXT.search(text))
    )
    explicit: list[str] = []
    for i, line in enumerate(lines):
        previous_end = None
        for m in _EXACT.finditer(line):
            if (
                not line[: m.start()].strip(" \x60")
                and i
                and _asks(lines[i - 1].rstrip(" :：") + " ", report)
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
            if _asks(line[: m.start()], report) or _SUFFIX.match(line[m.end() : m.end() + 64]):
                explicit.append(m.group())
                previous_end = m.end()
    if explicit:
        return Intent(tuple(dict.fromkeys(explicit)))
    # A bare first line is weaker than an actual question later in the report.
    if lines and _EXACT.fullmatch(first := lines[0].strip(" \x60()")):
        return Intent((first,))
    if any(_DIRECTIVE.fullmatch(s.strip(" .:：")) or _asks(s + " ", report) for s in lines):
        return fallback
    if report:
        return Intent(report=True, subject=prose)
    return fallback


def _eligible(ranked: list[Lead]) -> list[Lead]:
    return [item for item in ranked if item.score >= ranked[0].score * 0.38]


def _combine(heading: list[Lead], body: list[Lead]) -> list[Lead]:
    """Sum reciprocal file ranks. Prefer heading order on a tie, retain fuller locators."""
    locations: dict[str, Lead] = {}
    votes: dict[str, Fraction] = {}
    for ranking in (heading, body):
        for position, lead in enumerate(ranking, 1):
            key = lead.record.memory_id
            votes[key] = votes.get(key, Fraction()) + Fraction(1, position)
            locations[key] = lead
    return [locations[key] for key in sorted(votes, key=votes.__getitem__, reverse=True)]


def choices(
    root: Path, records: list[MemoryRecord], job: Intent, entries: tuple[Script, ...]
) -> tuple[str, list[Lead]]:
    if job.excluded:
        return "ABSENT", []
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
    matches = rank(root, records, primary, hints(primary))
    if scripted:
        matches = [scripted, *(r for r in matches if r.record.title != scripted.record.title)]
    if not matches:
        return "ABSENT", []
    first = matches[0]
    if not scripted and len(matches) > 1 and first.score == matches[1].score:
        repeated = first.lines[0].partition(":")[0] == matches[1].lines[0].partition(":")[0]
        if repeated or (len(matches) > 3 and matches[3].score == first.score):
            return "AMBIGUOUS", []
    body = _eligible(matches)
    # A short first line often names a feature more precisely than a long repro.
    # It cannot override an entry point, ambiguity, missing request or abstention.
    title, separator, _ = primary.partition("\n")
    if scripted or not separator or not 1 < len(title) <= 256:
        return "REPORT", body
    heading = rank(root, records, title, hints(title), separate_definitions=True)
    if not heading or (len(heading) > 1 and heading[0].score == heading[1].score):
        return "REPORT", body
    return "REPORT", _combine(_eligible(heading), body)
