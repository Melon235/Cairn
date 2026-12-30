"""One fixed editor policy. It gets no arm, evaluator, outcome or receipt fields."""

import ast
import re
import tomllib
from pathlib import Path

from cairn.safety import scan
from cloud.codex.p21 import packet
from cloud.codex.p21.core import IDENTIFIER, decode, exact, need, raw

CARD = "check/change.json"
_SCRIPT = re.compile(r"([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+):main")
_PATH = re.compile(r"""[^\s,;!?()\x60'"<>{}“”‘’，。；：！？、（）【】]+""")
_PY = re.compile(r"\.py(?:i)?(?![a-zA-Z0-9_])", re.I)
_FIND = re.compile(
    r"^(?:correction[.:]\s*)?(?:find|locate)\s+([a-z]\w*_[a-z0-9_]+)[.?!]?$", re.I
)
_HALT = re.compile(
    r"\b(?:revoked?|cancel(?:led)?|stop and wait|do not edit|withdrawn)\b|撤销|撤回|不要继续",
    re.I,
)
_TOKENS = re.compile(r"[A-Za-z0-9_]+")
_RESUME = re.compile(
    r"(?:continue where we left off|resume (?:our|the) (?:previous|last) (?:work|task|session)|继续上次的工作|接着上一轮的改动)[.。!]?",
    re.I,
)


def hold(task):
    return bool(_HALT.search(task))


def board(manifest, note):
    """Only information available to all participants, including the current-only arm."""
    mapping = tomllib.loads(manifest)["project"]["scripts"]
    exact(len(mapping), 2)
    card = decode(note.encode())
    exact(sorted(card), ["after", "before", "example", "exports", "instruction"])
    exact(sorted(card["exports"]), sorted(mapping))
    need(card["before"] != card["after"])
    options = {}
    for command, target in mapping.items():
        match = _SCRIPT.fullmatch(target)
        need(match and IDENTIFIER.fullmatch(command))
        module = match.group(1)
        path = "app/" + module.replace(".", "/") + ".py"
        symbol = card["exports"][command]
        need(path not in options and re.fullmatch(r"[a-z]\w+_[a-z0-9_]+", symbol))
        options[path] = dict(command=command, module=module, symbol=symbol)
    exact(len(options), 2)
    return card, options


def decide(task, manifest, note, opened):
    """Bind the current request first. Unresolved basenames and stops cannot be overruled."""
    _, options = board(manifest, note)
    if hold(task):
        return None, "withdrawn"
    paths = {
        re.sub(r"(?::[1-9]\d*|#L[1-9]\d*)$", "", token.removesuffix("."))
        for token in _PATH.findall(task)
        if _PY.search(token)
    }
    if paths:
        if len(paths) != 1:
            return None, "uncertain"
        val = paths.pop()
        matches = [p for p in options if val == (p if "/" in val else Path(p).name)]
        return (matches[0], "path") if len(matches) == 1 else (None, "uncertain")
    request = _FIND.fullmatch(task.strip())
    if request:
        matches = [p for p, v in options.items() if request[1] == v["symbol"]]
        return (matches[0], "symbol") if len(matches) == 1 else (None, "missing")
    # A named command, module or public identifier is already enough for the baseline.
    words = {w.lower() for w in _TOKENS.findall(task)}
    matches = [
        p
        for p, v in options.items()
        if v["command"] in words
        or v["symbol"] in words
        or re.search(r"(?<![\w.])" + re.escape(v["module"]) + r"(?!\w)", task)
    ]
    if len(matches) == 1:
        return matches[0], "public"
    if len(matches) > 1:
        return None, "conflict"
    counts = {p: len(set(v["symbol"].split("_")) & words) for p, v in options.items()}
    best = max(counts.values())
    related = [p for p, score in counts.items() if score == best and best >= 2]
    if len(related) == 1:
        return related[0], "public_words"
    if opened in options:
        if _RESUME.fullmatch(task.strip()):
            return opened, "resume"
        # Only a current, corroborated lead may clarify an implicit report.
        if opened in related:
            return opened, "report"
    return None, "unresolved"


def patch(path, source, manifest, note):
    """A one-site patch with a public example. The independent grade never reads it as truth."""
    card, options = board(manifest, note)
    need(path in options)
    old, new = card["before"], card["after"]
    need(old and new and source.count(old) == 1 and new not in source)
    symbol = options[path]["symbol"]
    (node,) = [
        n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == symbol
    ]
    need(old in ast.get_source_segment(source, node))
    code = source.replace(old, new)
    ast.parse(code)
    example = dict(command=options[path]["command"], **card["example"])
    result = {path: code, packet.SPECIMEN: raw(example).decode() + "\n"}
    for body in result.values():
        need(0 < len(body.encode()) <= 1600)
        scan(body.encode())
    return result
