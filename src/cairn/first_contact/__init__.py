"""Opt-in handoff reader. Only the trusted caller supplies pins and manifest scope."""

from dataclasses import replace
from pathlib import Path
from typing import Any

from ..code import snapshot
from ..dsh_recall import Recall, _retrieval
from ..dsh_search import LocalHistory, focus
from ..errors import require
from ..evidence import Evidence, TrustedRetrievalScope
from ..git import commit
from ..guided import GuidedHistory, _build, previous_paths
from ..safety import canonical, scan
from ..service import MemoryService
from .manifest import Manifest, Pins, Script, scripts
from .select import select

__all__ = ["Manifest", "Pins", "search"]


class Reader(GuidedHistory):
    """Filter imported history only. The ordinary rules and evidence pipeline stays in charge."""

    def __init__(
        self, root: Path, text: str, request: Recall, pins: Pins, entries: tuple[Script, ...]
    ):
        super().__init__(root, text, pins.previous, request)
        self.prior_topics: tuple[str, ...] = ()
        self.entries = entries
        self.decision = "ABSENT"
        self.reports = False

    def retrieve(self, query: str, scope: TrustedRetrievalScope) -> Evidence:
        if self.direct:
            self.decision = "DIRECT"
            return super().retrieve(query, scope)
        base = LocalHistory.retrieve(self, query, scope)
        prior = previous_paths(self.directory, self.previous) if self.previous else frozenset()
        records = [r for r in scope.records if r.memory_id in self.history]
        self.decision, choices = select(
            self.directory,
            records,
            query,
            self.aliases,
            prior,
            self.entries,
            self.prior_topics,
            reports=self.reports,
        )
        self.ranking = "LOCAL_HANDOFF"
        self.protected.clear()
        self.locators.clear()
        self.calls.clear()
        self.narrow.clear()
        retained = [doc for doc in base.documents if doc["memory_id"] not in self.history]
        for lead in choices[:3]:
            record = lead.record
            self.hits[record.memory_id] = [1]
            self.locators[record.memory_id] = lead.lines[0]
            retained.append(
                dict(
                    memory_id=record.memory_id,
                    record_version=record.record_version,
                    content=", ".join(lead.lines),
                    ordering=self.ranking,
                )
            )
        self.limited = len(choices) > 3
        self.matches = replace(base, documents=tuple(retained))
        return self.matches


def _bound(
    service: MemoryService, request: Recall, root: Path, pins: Pins
) -> tuple[Script, ...]:
    require(
        root == service.bound.repo
        and pins.project == service.bound.project_id
        and pins.workspace == service.bound.workspace_id,
        "PROJECT_NOT_BOUND",
    )
    require(request.scope == pins.scope, "SCOPE_DENIED")
    require(commit(root) == pins.head, "VERSION_UNRESOLVED")
    require(service.store.head() == pins.revision, "REVISION_CONFLICT")
    if pins.manifest or pins.previous:
        require(not snapshot(root).dirty, "VERSION_UNRESOLVED")
    return scripts(root, pins)


def search(
    service: MemoryService,
    request: Recall,
    cwd: Path,
    *,
    pins: Pins,
    prior_topics: tuple[str, ...] = (),
    reports: bool = False,
) -> dict[str, Any]:
    """Return a bounded display plus host-only provenance for one read, never an authorization."""
    root = cwd.resolve()
    scan(canonical(request))
    entries = _bound(service, request, root, pins)
    text = focus(request.task, request.intents)
    reader = Reader(root, text, request, pins, entries)
    require(not prior_topics or (pins.previous and len(prior_topics) <= 128))
    reader.prior_topics = prior_topics
    require(type(reports) is bool)
    reader.reports = reports and not (pins.manifest or pins.previous)
    result = _build(service, request, root, text, reader)
    info = result["memory"]
    require(info["head"] == pins.head, "VERSION_UNRESOLVED")
    require(info["revision"] == pins.revision, "REVISION_CONFLICT")
    require(_bound(service, request, root, pins) == entries, "SOURCE_UNVERIFIED")
    status = _retrieval("handoff", reader, pins.revision, info.get("degraded", []))
    positions = {row["id"]: n for n, row in enumerate(info["evidence"], 1)}
    status.update(
        decision=reader.decision,
        parent_flow=[],
        lexical_protection=[
            {"reason": reason, "position": positions.get(mid, 0)}
            for mid, reason in reader.protected.items()
        ],
        task_bytes=len(request.task.encode()),
        query_bytes=len(text.encode()),
        admitted=0,
    )
    if request.entry_limit is not None:
        status["entry_limit"] = request.entry_limit
    scan(canonical(status))
    return {"format": 2, **result, "retrieval": status}
