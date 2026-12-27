"""Require positive scoped evidence. An ambiguous launch point cannot break a tie."""

import re
from collections.abc import Iterable
from pathlib import Path

from ..guided.rank import Lead, _read, rank
from ..guided.words import hints, tokens
from ..models import MemoryRecord
from ..safety import sha
from .manifest import Script

# Small bilingual groups for matching command or module components, never complete paths.
_TERMS = """
configuration config environment env 配置 环境变量
package pack bundle packaging installer 打包 安装包
scan lint audit inspect scanner 扫描 静态分析
stock inventory warehouse bin bins 库存 库位 仓储
reading readings sensor sensors meter 读数 传感器
note notes notebook memo 笔记 便签
room rooms meeting 会议室 房间
booking bookings reserve reservation reservations 预订 预约
order orders purchase 订单 采购
invoice invoices billing 发票 账单
ledger accounting 记账 总账
import ingest ingestion 导入 采集
export dump exporter 导出 转储
report reports reporting 报表 报告
schedule scheduler calendar 日历 日程
search find lookup 搜索 查找
cache caches caching 缓存
queue queues enqueue 队列 入队
sync synchronize synchronization 同步
translate translation locale 翻译 本地化
convert conversion converter 转换
validate validation validator 校验
backup archive snapshot 备份 归档
restore recover recovery 恢复
"""
_GROUPS = [line.split() for line in _TERMS.strip().splitlines()]
_NOISE = tokens(
    "generic current name method function implementation file project code command "
    "test check path change update entry point result find lookup show where how "
    "example api app cli py script module service main new edit help tool"
)
_EXACT = re.compile(r"(?<![a-zA-Z0-9_])(?:[a-zA-Z][a-zA-Z0-9]*_)+[a-zA-Z0-9_]+(?!\w)", re.ASCII)
_CONTINUE = re.compile(
    r"^(?:继续|接着|延续)(?:上次|上轮|之前)?(?:的)?(?:工作|任务|改动)?[。！! ]*$"
    r"|^(?:continue|resume)(?: (?:the )?(?:last |previous )?(?:work|task))?[.! ]*$",
    re.I,
)


# Split only whole compounds of two known English terms. Bare substring
# matches, e.g. "room" in "mushroom", cannot identify an entry point.
_PARTS = {word for group in _GROUPS for word in group if word.isascii()} | {
    "book",
    "manager",
    "tools",
    "tool",
    "log",
    "client",
    "server",
    "app",
    "cli",
}


def _topics(text: str, *, identifier: bool = False) -> set[str]:
    words = set(tokens(text))
    if identifier:
        for term in tuple(words):
            for cut in range(3, min(25, len(term) - 2)):
                if term[:cut] in _PARTS and term[cut:] in _PARTS:
                    words.update((term[:cut], term[cut:]))
    for group in _GROUPS:
        if any(word in (words if word.isascii() else text) for word in group):
            words.add(group[0])
    return words - _NOISE


def topics(task: str) -> tuple[str, ...]:
    """Host-only overlap signal from a verified ticket. Never store its raw text."""
    generic = tokens(
        "add help project check test code file implementation update function method command edit current change"
    )
    words = tokens(task + " " + hints(task)) - generic
    return tuple(sha(b"handoff-v1\0" + w.encode()) for w in sorted(words)[:128])


def _entry(
    root: Path,
    records: list[MemoryRecord],
    query: str,
    scripts: tuple[Script, ...],
    *,
    continuation: bool = False,
) -> tuple[Lead | None, set[str]]:
    """Only credit a unique, current, published command with matching subject matter."""
    related = _topics(query)
    if (not related and not continuation) or not scripts:
        return None, set()
    names = {path for s in scripts for path in s.paths}
    candidates = [r for r in records if r.title in names]
    verified = {
        r.title: (r, signals)
        for r, signals in _read(root, candidates, frozenset(), functions_only=True)
    }
    votes: dict[tuple[str, str], tuple[int, Lead]] = {}
    for script in scripts:
        present = [p for p in script.paths if p in verified]
        if len(present) != 1:
            continue
        rec, signals = verified[present[0]]
        lines = [
            s.line
            for s in signals
            if s.line.partition(":")[0] == script.symbol and "[" not in s.line
        ]
        if len(lines) != 1:
            continue
        label = script.command + " " + script.module
        count = 1 if continuation else len(related & _topics(label, identifier=True))
        key = (rec.title, lines[0])
        if count and (key not in votes or count > votes[key][0]):
            votes[key] = (count, Lead(rec, float(count), (lines[0],)))
    if not votes:
        return None, set()
    best = max(n for n, _ in votes.values())
    winners = {path for path, (n, _) in votes.items() if n == best}
    if len(winners) != 1:
        return None, {path for path, _ in winners}
    return votes[next(iter(winners))][1], set()


_FAMILIES = [
    frozenset(row.split())
    for row in (
        "preserve preserved preserving preservation",
        "neighbor neighbors neighboring neighbour neighbours neighbouring adjacent",
        "serialize serialise serialized serialised serialization serialisation",
        "identify identified identifying identifier",
        "associate associated association",
        "resume resumes resuming resumed",
        "replay replays replayed replaying",
        "retain retains retained retaining",
        "rebuild rebuilding rebuilt",
        "supply supplied supplies",
        "sanitize sanitise sanitization sanitized",
        "validate validated validating",
        "upgrade upgrades upgrading upgraded",
        "acknowledge acknowledged acknowledgement",
        "migrate migration migrating migrated",
        "compare comparison compared comparing",
        "normalize normalise normalized normalised normalization",
        "deploy deployment deployed deploying",
        "connect connected connection connections",
        "synchronize synchronized synchronization",
        "publish publication published publishing",
        "install installed installer installation",
        "apply applied applicable applicability",
    )
]


def _related(text: str, aliases: str) -> str:
    words = tokens(text + " " + aliases)
    terms = {item for family in _FAMILIES if family & words for item in family}
    return " ".join((aliases, *sorted(terms - words))).strip()


def _line_names(lead: Lead) -> Iterable[str]:
    for line in lead.lines:
        yield line.partition(":")[0].rpartition(".")[2]


_DIRECTIVE = re.compile(
    r"(?:\b(?:find|locate|look\s+up|where\s+(?:is|are|do|does)|go\s+to|definition\s+of|"
    r"which\s+(?:file|module)|(?:is|are)\s+(?:implemented|defined)|search\s+for|"
    r"show(?:\s+me)?\s+(?:the\s+)?(?:definition|implementation))\b"
    r"|查找|寻找|搜索|定位|在哪里|在哪儿|在哪个文件|哪里定义|定义在|在哪定义|的定义|的实现位置|哪个模块|跳到|只找|精确匹配)",
    re.I,
)


def narrative(text: str) -> bool:
    """Excerpts in a bug report are context. Direct lookup instructions stay restrictive."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 2 or not _EXACT.search(text):
        return False
    if _EXACT.fullmatch(lines[0].strip(" \x60()")):
        return False
    if any(_DIRECTIVE.search(line) and _EXACT.search(line) for line in lines):
        return False
    if _DIRECTIVE.match(lines[0]) or any(_DIRECTIVE.fullmatch(line) for line in lines):
        return False
    return any(
        len(re.findall(r"\b[A-Za-z]+(?:'[a-z]+)?\b", line)) >= 6
        or len(re.findall(r"[\u3400-\u9fff]", line)) >= 8
        for line in lines
        if not line.startswith((">>>", "...", "#", "\x60\x60\x60"))
    )


def select(
    root: Path,
    records: list[MemoryRecord],
    query: str,
    aliases: str,
    prior: frozenset[str],
    scripts: tuple[Script, ...],
    prior_topics: tuple[str, ...] = (),
    *,
    reports: bool = False,
) -> tuple[str, list[Lead]]:
    """A delivery is a scoped tie breaker, never a license to answer a new topic."""
    names = set(_EXACT.findall(query))
    if not names and prior and _CONTINUE.fullmatch(query.strip()):
        resume = rank(root, [r for r in records if r.title in prior], "", "", prior)
        return "PREVIOUS" if resume else "ABSENT", resume
    prose = reports and not prior and not scripts and narrative(query)
    leads = (
        rank(root, records, query, aliases)
        if prose
        else rank(root, records, query, _related(query, aliases), separate_definitions=True)
    )
    if names and not prose:
        exact = [lead for lead in leads if names.intersection(_line_names(lead))]
        if not exact:
            return "ABSENT", []
        if len(names) == 1 and len(exact) > 1 and exact[0].score == exact[1].score:
            return "AMBIGUOUS", []
        return "SYMBOL", exact
    front, tied = _entry(root, records, query, scripts)
    # An entry is a navigation hint. A matching declaration within a real
    # implementation has higher priority than the module's generic launcher.
    if front:
        same = next((r for r in leads if r.record.title == front.record.title), None)
        if same and (leads[0] == same or leads[0].score < 3):
            # Keep the navigation evidence alongside the strongest local symbol.
            # Otherwise the caller cannot tell why this entry was selected.
            lines = tuple(dict.fromkeys((same.lines[0], *front.lines, *same.lines)))[:2]
            return "ENTRY", [
                Lead(same.record, same.score, lines),
                *(r for r in leads if r != same and r.score >= max(3, 0.85 * same.score)),
            ]
        if (
            not leads
            or leads[0].score < 3
            or (len(leads) > 1 and leads[0].score == leads[1].score)
        ):
            return "ENTRY", [front]
    if tied and (not leads or leads[0].record.title in tied):
        return "AMBIGUOUS", []
    if (
        not front
        and not tied
        and len(prior) == 1
        and prior_topics
        and (not leads or (len(leads) > 1 and leads[0].score == leads[1].score < 1.0))
        and len(set(topics(query)).intersection(prior_topics)) >= 2
    ):
        # The client presents a navigation anchor for the same line of work.
        # Never promote a non-launcher or override a distinct subject or an exact miss.
        launcher, _ = _entry(
            root, [r for r in records if r.title in prior], query, scripts, continuation=True
        )
        if launcher:
            return "CONTINUATION", [launcher]
    if not leads or not (tokens(query + " " + aliases) - _NOISE):
        return "ABSENT", []
    high = leads[0].score
    close = [r for r in leads if r.score >= 0.85 * high]
    selected = [r for r in close if r.record.title in prior]
    if len(selected) == 1:
        first = selected[0]
        leads = [first, *(r for r in leads if r != first)]
    elif (
        len(close) > 1
        and close[1].score == high
        and close[0].lines[0].partition(":")[0] == close[1].lines[0].partition(":")[0]
    ):
        return "AMBIGUOUS", []
    if len(close) >= 4 and high == leads[3].score:
        return "AMBIGUOUS", []
    if prose:
        return "REPORT", [r for r in leads if r.score >= high * 0.38]
    return "PREVIOUS" if len(selected) == 1 else "MATCH", [
        r for r in leads if r.score >= high * 0.5
    ]
