"""Continuation from a host-verified delivery, never a client assertion of success."""

import re
import stat
from pathlib import Path
from typing import Literal

from pydantic import Field

from cairn.code import snapshot
from cairn.context import TaskScope
from cairn.errors import require
from cairn.first_contact.bridge import Accepted, Profile, Turn
from cairn.first_contact.select import _CONTINUE, _EXACT
from cairn.git import commit, git
from cairn.guided import previous_paths
from cairn.guided.rank import Lead, rank
from cairn.guided.words import _PHRASES, VOCAB, tokens
from cairn.models import Commit, Digest, Id, MemoryRecord, Model, RelativePath
from cairn.safety import MAX_FILE, canonical, relative, safe_path, sha

from .reports import change_subject, subject_lines

_ONLY = re.compile(
    r"(?:继续|接着|接续|恢复|延续)(?:上次|上一个|上轮|刚才|之前|上回|上一轮)(?:的)?"
    r"(?:工作|任务|改动|修改|修复|开发|进度|会话|未完成的工作)?(?:继续|做)?(?:吧)?"
    r"|(?:please\s+)?(?:resume|continue|pick up)(?:\s+from)?(?:\s+(?:the|our|my))?"
    r"(?:\s+(?:last|previous|prior|earlier))?(?:\s+(?:work|task|session|changes?|fix|ticket))?"
    r"|(?:continue|resume|pick up) (?:from )?where (?:we|you|i) left off",
    re.IGNORECASE,
)
_SWITCH = re.compile(
    r"(?:换个话题|换个任务|改做|切换到|另一个项目|不要继续|不再继续|与之前无关|"
    r"\b(?:unrelated|instead|switch to|different task|new topic|stop working on)\b)",
    re.IGNORECASE,
)
_COMMON = tokens(
    "please continue previous last prior again task ticket project session work update code "
    "add change fix fail improve check test current new issue file command module command "
    "function support problem feature error existing implement continue handle should resume "
    "today second step acceptance run example debug mode missing just need another same "
    "bug repair investigate finish resolve find lookup search show where locate review "
    "failure failed broken crash regression reproduce wrong unexpected implement correct fix"
)
_SKIP_DIRS = {"tests", "test", "testing", "check", "checks", "fixtures", "examples"}


def concepts(task: str) -> tuple[str, ...]:
    """A shared generic verb or workflow term is insufficient to resume a task."""
    # Count a compound or a translation with several aliases as one clue.
    # Do not mix these topics with receipts from the earlier token scheme.
    subject = change_subject(task)
    prose = "\n".join(subject_lines(subject if subject is not None else task))
    surface = re.findall(r"[a-zA-Z_][a-zA-Z_0-9]*", prose)
    surface.extend(VOCAB[k].split()[0] for k in _PHRASES.findall(prose))
    terms: set[str] = set()
    for word in surface:
        whole = word.lower().strip("_")
        keys = tokens(whole)
        if keys:
            terms.add(next(iter(keys)) if len(keys) == 1 else whole)
    return tuple(sha(b"continuity-3\0" + w.encode()) for w in sorted(terms - _COMMON)[:128])


def resume_only(text: str) -> bool:
    query = text.strip().rstrip(".!。！").strip()
    return bool(_CONTINUE.fullmatch(query) or _ONLY.fullmatch(query))


class Change(Model):
    path: RelativePath
    content: Digest


class Receipt(Turn):
    """The trusted supervisor binds these fields to an independently verified digest.

    Passing a self-computed digest from a tool or ticket is never authentication.
    """

    project: Id
    workspace: Id
    scope_sha256: Digest
    commit: Commit
    result: Literal["ACCEPTED", "FAILED"]
    delivery_sha256: Digest
    topics: tuple[Digest, ...] = Field(max_length=128)
    changes: tuple[Change, ...] = Field(min_length=1, max_length=4)
    primary: RelativePath | None = None

    def accepted(self, expected: str) -> Accepted:
        require(expected == sha(canonical(self)), "SOURCE_UNVERIFIED")
        return Accepted(
            batch=self.batch,
            line=self.line,
            arm=self.arm,
            step=self.step,
            project=self.project,
            workspace=self.workspace,
            commit=self.commit,
            receipt_sha256=expected,
            topics=self.topics,
        )


def production(path: str) -> bool:
    p = Path(path)
    return bool(
        path.endswith(".py")
        and not p.name.startswith("test_")
        and not p.name.endswith("_test.py")
        and p.name != "conftest.py"
        and not _SKIP_DIRS.intersection(p.parts)
    )


def changes(root: Path, previous: str) -> tuple[Change, ...]:
    items = []
    for name in sorted(previous_paths(root, previous)):
        path = safe_path(root / relative(name))
        row = git(root, "ls-tree", "-z", previous, "--", name)
        prefix, sep, suffix = row.partition(b"\t")
        require(
            sep and prefix.startswith(b"100644 blob ") and suffix == name.encode() + b"\0",
            "SOURCE_UNVERIFIED",
        )
        info = path.lstat()
        require(
            stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= MAX_FILE,
            "SOURCE_UNVERIFIED",
        )
        with path.open("rb") as handle:
            raw = handle.read(MAX_FILE + 1)
        require(
            len(raw) == info.st_size
            and git(root, "hash-object", "--stdin", data=raw).strip() == prefix.split()[-1],
            "SOURCE_UNVERIFIED",
        )
        items.append(Change(path=name, content=sha(raw)))
    return tuple(items)


def capture(
    root: Path,
    turn: Turn,
    *,
    project: str,
    workspace: str,
    scope: TaskScope,
    task: str,
    outcome: Literal["ACCEPTED", "FAILED"],
    delivery: str,
    primary: str | None = None,
) -> Receipt:
    """Form a commitment after the host has the final artifacts and judgment. No signing."""
    before = snapshot(root)
    require(not before.dirty, "VERSION_UNRESOLVED")
    items = changes(root, before.head_commit)
    require(
        primary is None
        or (
            outcome == "ACCEPTED" and primary in {i.path for i in items} and production(primary)
        ),
        "SOURCE_UNVERIFIED",
    )
    require(snapshot(root).fingerprint == before.fingerprint, "VERSION_UNRESOLVED")
    return Receipt(
        **turn.model_dump(),
        project=project,
        workspace=workspace,
        scope_sha256=sha(canonical(scope)),
        commit=before.head_commit,
        result=outcome,
        delivery_sha256=delivery,
        topics=concepts(task),
        changes=items,
        primary=primary,
    )


def bind(root: Path, profile: Profile, receipt: Receipt | None) -> Receipt | None:
    if receipt is None:
        require(
            profile.turn.step == 1 and profile.last is None and not profile.pins.previous,
            "SOURCE_UNVERIFIED",
        )
        return None
    profile = Profile.model_validate_json(canonical(profile))
    last = profile.last
    require(last and profile.turn.step > 1, "SOURCE_UNVERIFIED")
    assert last is not None
    evidence = Receipt.model_validate_json(canonical(receipt))
    require(
        evidence.accepted(last.receipt_sha256) == last
        and evidence.scope_sha256 == sha(canonical(profile.pins.scope)),
        "SOURCE_UNVERIFIED",
    )
    require(
        commit(root) == profile.pins.head and not snapshot(root).dirty, "VERSION_UNRESOLVED"
    )
    require(evidence.changes == changes(root, evidence.commit), "SOURCE_UNVERIFIED")
    require(len(set(evidence.topics)) == len(evidence.topics), "SOURCE_UNVERIFIED")
    if evidence.primary:
        require(
            evidence.result == "ACCEPTED"
            and production(evidence.primary)
            and evidence.primary in {c.path for c in evidence.changes},
            "SOURCE_UNVERIFIED",
        )
    return evidence


def choose_prior(
    root: Path,
    records: list[MemoryRecord],
    query: str,
    receipt: Receipt | None,
    current: tuple[str, list[Lead]],
) -> tuple[str, list[Lead]]:
    """Constrain prior influence to an explicit resume or a well-supported topic tie."""
    explicit = resume_only(query)
    if (
        not receipt
        or receipt.result != "ACCEPTED"
        or _SWITCH.search(query)
        or _EXACT.search(query)
    ):
        return ("ABSENT", []) if explicit else current
    if not explicit:
        shared = set(concepts(query)) & set(receipt.topics)
        if len(shared) < 2:
            return current
    permitted = {r.path: r.content for r in receipt.changes if production(r.path)}
    if not receipt.primary and len(permitted) != 1:
        return ("AMBIGUOUS" if permitted else "ABSENT", []) if explicit else current
    target = receipt.primary or next(iter(permitted))
    visible = [
        r
        for r in records
        if r.title == target and r.sources and r.sources[0].content_sha256 == permitted[target]
    ]
    if len(visible) != 1:
        return ("ABSENT", []) if explicit else current
    anchor = rank(root, visible, "", "", frozenset([target]))
    if len(anchor) != 1:
        return ("ABSENT", []) if explicit else current
    if explicit:
        return "PREVIOUS", anchor
    reason, choices = current
    if reason in {"ENTRY", "SYMBOL", "DIRECT", "REPORT"}:
        return current
    if reason == "ABSENT":
        return "CONTINUATION", anchor
    # Only an equally strong current match can break a tie. A new file's clear
    # evidence cannot be replaced by a signed but no longer relevant previous one.
    if choices and len(choices) > 1 and choices[0].score == choices[1].score:
        for lead in choices:
            if lead.record.title == target and lead.score == choices[0].score:
                return "CONTINUATION", [lead, *(r for r in choices if r != lead)]
    return current
