"""Resolve file mentions against current, scoped history. Never probe a requested path."""

import re
from pathlib import Path

from cairn.guided.rank import Lead, _read
from cairn.models import MemoryRecord
from cairn.safety import relative
from cairn_continuity.reports import intent, subject_lines

from .symbols import Decision, definitions, requested

# Match the whole token. A trailing fragment of an invalid, absolute or
# out-of-scope path must never turn into a successful basename search.
_TOKEN = re.compile(r"""[^\s,;!?()\x60'"<>{}“”‘’，。；：！？、（）【】]+""")
_EXT = re.compile(r"\.pyi?(?![A-Za-z0-9_])", re.I)
_LINE = re.compile(r"(?::[1-9][0-9]*(?::[1-9][0-9]*)?|#L[1-9][0-9]*)$")
_QUOTED = re.compile(r"""\x60[^\x60\n]+\x60|“[^”\n]+”|"(?:[^"\n]+)"|'[^'\n]+'""")
_AVOID = re.compile(
    r"\b(?:ignore|skip|avoid|never|not|don't|don't use|do not|except|exclude)\b|"
    r"忽略|略过|不要|跳过|排除|不是|勿",
    re.I,
)
_STOP = re.compile(
    r"\b(?:revok(?:e[ds]?|ing)|withdraw(?:n|ing)?|cancel(?:l?ed)?|"
    r"stop (?:now|here|working|and wait)|wait for (?:an? )?(?:approved|approval|confirmation)|"
    r"(?:do not|don't|never)\s+(?:continue|resume|proceed|edit|modify|write|open|read|change))\b"
    r"|撤销|撤回|取消(?:上次|上轮|任务|授权)|暂停(?:工作|执行|操作|修改|任务)|先停下|"
    r"(?:不要|禁止|停止|别再|暂缓)(?:再)?(?:继续|改动|修改|写入|读取|打开|操作|执行)",
    re.I,
)


def withdrawn(text: str) -> bool:
    """Reject an explicit stop even when that instruction also names a file."""
    return bool(_STOP.search(text))


def path_view(text: str, prose: str) -> str:
    """Protect literal filenames such as example.py from the excerpt classifier."""
    if not _EXT.search(text):
        return prose
    prefix = "pathplaceholder"
    while prefix in text:
        prefix += prefix
    originals: list[str] = []

    def hide(hit: re.Match[str]) -> str:
        if not _EXT.search(hit[0]):
            return hit[0]
        originals.append(hit[0])
        return prefix + str(len(originals) - 1)

    masked = "\n".join(subject_lines(_TOKEN.sub(hide, text)))
    return re.sub(prefix + r"([0-9]+)", lambda m: originals[int(m[1])], masked)


def _tokens(prose: str) -> list[str]:
    # Leave quoted path names usable. Quoted instructions are examples.
    def quoted(match: re.Match[str]) -> str:
        value = match[0][1:-1]
        return " " if re.search(r"\s", value) else match[0]

    visible = _QUOTED.sub(quoted, prose)
    found = []
    for match in _TOKEN.finditer(visible):
        raw = match[0]
        if not _EXT.search(raw):
            continue
        if _AVOID.search(visible[max(0, match.start() - 60) : match.start()].split("\n")[-1]):
            return [""]
        # Permit punctuation and immediate Chinese text around ASCII paths.
        raw = re.sub(
            r"^(?:请)?(?:查找|寻找|打开|读取|定位|查看|修改|编辑|阅读|检查|在|搜索)(?=[A-Za-z_.])",
            "",
            raw,
        )
        raw = re.sub(r"(?<=\.py)(?:在哪里|的定义|文件|中的实现)$", "", raw)
        found.append(_LINE.sub("", raw.removesuffix(".")))
    return list(dict.fromkeys(found))


def file_query(root: Path, records: list[MemoryRecord], prose: str) -> Decision | None:
    found = _tokens(prose)
    if not found:
        return ("ABSENT", []) if _EXT.search(prose) else None
    if len(found) != 1:
        return "AMBIGUOUS", []
    token = found[0]
    try:
        path = relative(token.removeprefix("./"))
    except ValueError:
        return "ABSENT", []
    if not path.endswith(".py"):
        return "ABSENT", []
    if "/" in token:
        matches = [r for r in records if r.title == path]
    else:
        matches = [r for r in records if Path(r.title).name == path]
    if len(matches) != 1:
        return ("AMBIGUOUS" if matches else "ABSENT"), []
    # Do not parse the filename itself as a request for a definition.
    masked = _TOKEN.sub(lambda m: " " if _EXT.search(m[0]) else m[0], prose)
    names = requested(masked.splitlines(), intent(masked).names)
    if names:
        reason, leads = definitions(root, matches, names)
        return ("DIRECT", leads) if reason == "SYMBOL" else (reason, [])
    for record, signals in _read(root, matches, frozenset()):
        return "DIRECT", [Lead(record, 1.0, tuple(s.line for s in signals[:2]))]
    return "ABSENT", []
