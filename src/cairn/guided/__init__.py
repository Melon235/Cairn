"""Opt-in, local, bilingual Python recall. Uses the normal authoritative context builder."""

from dataclasses import replace
from pathlib import Path
from typing import Any

from ..checks import working_digest
from ..code import snapshot
from ..context import ContextRequest, QueryService
from ..dsh_display import Budget
from ..dsh_history import HISTORY_TAG
from ..dsh_recall import Recall, _assemble, _minimum, _note
from ..dsh_search import _PY_PATH, LocalHistory, focus
from ..errors import require
from ..evidence import Evidence, TrustedRetrievalScope
from ..git import check_oid, commit, git
from ..safety import canonical, scan
from ..service import MemoryService
from .rank import rank
from .words import hints


def previous_paths(root: Path, previous: str) -> frozenset[str]:
    """Only a single-parent delivery at HEAD or immediately before a public-check commit."""
    check_oid(previous)
    head = commit(root)

    def parent(rev: str) -> str:
        row = git(root, "rev-list", "--parents", "-1", rev, "--").decode().split()
        require(len(row) == 2 and row[0] == rev, "VERSION_UNRESOLVED")
        return check_oid(row[1])

    require(previous == head or previous == parent(head), "VERSION_UNRESOLVED")

    def paths(start: str, end: str) -> set[str]:
        raw = git(
            root,
            "diff-tree",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--name-only",
            "-r",
            "-z",
            start,
            end,
            "--",
        )
        return {path.decode() for path in raw.split(b"\0") if path.endswith(b".py")}

    changed = paths(parent(previous), previous)
    require(0 < len(changed) <= 4, "VERSION_UNRESOLVED")
    require(not changed.intersection(paths(previous, head)), "VERSION_UNRESOLVED")
    return frozenset(changed)


class GuidedHistory(LocalHistory):
    """An evidence reader receives scoped and current records, never a repository catalogue."""

    def __init__(self, root: Path, text: str, previous: str | None, request: Recall):
        self.direct = bool(request.intents or _PY_PATH.search(text))
        aliases = "" if self.direct else hints(text)
        if len(text) + 1 + len(aliases) > 32768:
            aliases = ""
        super().__init__(
            (text, aliases) if aliases else request.intents, root=root, recover=request.details
        )
        self.directory = root
        self.aliases = aliases
        self.previous = previous
        self.limited = False

    def retrieve(self, query: str, scope: TrustedRetrievalScope) -> Evidence:
        # Preserve lessons, decisions, Wiki section dependencies and ordinary user facts.
        baseline = super().retrieve(query, scope)
        if self.direct:
            require(self.previous is None, "INVALID_REQUEST")
            return baseline
        prior = previous_paths(self.directory, self.previous) if self.previous else frozenset()
        records = [r for r in scope.records if r.memory_id in self.history]
        ranked = rank(self.directory, records, query, self.aliases, prior)
        if not ranked:
            return baseline
        guides = []
        self.ranking = "LOCAL_GUIDED"
        # Leave room for a supporting module (e.g. caller and storage layer),
        # without filling every available slot with isolated word matches.
        threshold = ranked[0].score * 0.38
        for lead in ranked[:3]:
            if lead.score < threshold:
                break
            rec = lead.record
            mid = rec.memory_id
            self.hits[mid] = [1]
            self.locators[mid] = lead.lines[0]
            guides.append(
                dict(
                    memory_id=mid,
                    record_version=rec.record_version,
                    content=", ".join(lead.lines),
                    ordering=self.ranking,
                )
            )
        kept = [d for d in baseline.documents if d["memory_id"] not in self.history]
        omitted = self.history.difference(d["memory_id"] for d in guides)
        self.limited = len(guides) < len(ranked) or any(
            d["memory_id"] in omitted for d in baseline.documents
        )
        self.matches = replace(baseline, documents=tuple(kept + guides))
        return self.matches


def search(
    service: MemoryService, request: Recall, cwd: Path, *, previous: str | None = None
) -> dict[str, Any]:
    """Return the bounded display and the versioned memory for local detail resolution."""
    require(cwd.resolve() == service.bound.repo, "PROJECT_NOT_BOUND")
    scan(canonical(request))
    if previous is not None:
        check_oid(previous)
    text = focus(request.task, request.intents)
    local = GuidedHistory(cwd, text, previous, request)
    return _build(service, request, cwd, text, local)


def _build(
    service: MemoryService, request: Recall, cwd: Path, text: str, local: GuidedHistory
) -> dict[str, Any]:
    """Both installed readers share the same context, projection and final source checks."""
    previous = local.previous
    query = QueryService(service, local)
    query.relations = True
    pack = query.context(
        ContextRequest(task=text, phase="implement", scope=request.scope, token_budget=96000),
        ranked_only=True,
        imported=HISTORY_TAG,
    )
    require(not pack.error_code, pack.error_code or "MEMORY_NOT_READY")
    require(not pack.coverage.unresolved_scope_count and not pack.conflicts, "MEMORY_NOT_READY")
    if previous:
        require(not pack.code_snapshot.dirty, "VERSION_UNRESOLVED")
    rules = []
    for rule in pack.mandatory_constraints:
        require(rule.get("source_status") != "NEEDS_REVIEW", "SOURCE_UNVERIFIED")
        rules.append(_note(rule, rule["body"], cwd))
    info: dict[str, Any] = dict(
        project=pack.project_id,
        head=pack.code_snapshot.head_commit,
        revision=pack.memory_revision,
        ranking=local.ranking,
        partial=local.limited,
        rules=rules,
        evidence=[],
        wiki=[],
    )
    if request.details:
        info["snapshot"] = pack.code_snapshot.fingerprint
    if pack.degradation_reasons:
        info.update(
            indexed=pack.indexed_memory_revision, degraded=list(pack.degradation_reasons)
        )
    budget = Budget(request.max_bytes, True, request.check_root)
    if request.minimum:
        info["minimum"] = _minimum(request, cwd)
        budget.labels(info["minimum"])
    require(budget.fits(info), "MANDATORY_CONTEXT_OVERFLOW")
    _assemble(pack, local, info, cwd, budget, request.model_copy(update={"task": text}))
    require(budget.fits(info), "MANDATORY_CONTEXT_OVERFLOW")
    # The authoritative index checks both Git revisions. Also fail closed on
    # uncommitted edits to a displayed source, including rule and section dependencies.
    used = {
        (item["id"], item["version"])
        for group in ("rules", "evidence", "more")
        for item in info.get(group, ())
        if item.get("kind") != "WIKI"
    }
    for group in (
        pack.mandatory_constraints,
        pack.lessons,
        pack.implementation_facts,
        pack.decisions,
        pack.concepts,
    ):
        for entry in group:
            key = (entry["memory_id"], entry["record_version"])
            if key in used:
                require(
                    all(
                        working_digest(cwd / s["path"]) == s["content_sha256"]
                        for s in entry["sources"]
                    ),
                    "SOURCE_UNVERIFIED",
                )
                used.remove(key)
    require(not used, "SOURCE_UNVERIFIED")
    view = budget.view(info)
    scan(canonical(info))
    scan(canonical(view))
    require(snapshot(cwd).fingerprint == pack.code_snapshot.fingerprint, "VERSION_UNRESOLVED")
    require(service.store.head() == pack.memory_revision, "REVISION_CONFLICT")
    return {"memory": info, "display": view}
