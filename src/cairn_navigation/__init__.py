"""Explicitly selected, bounded project navigation on the existing trust contract."""

from dataclasses import replace
from pathlib import Path
from typing import Any

from cairn.dsh_recall import Recall, _retrieval
from cairn.dsh_search import LocalHistory, focus
from cairn.errors import require
from cairn.evidence import Evidence, TrustedRetrievalScope
from cairn.first_contact import _bound
from cairn.first_contact.bridge import Profile
from cairn.guided import _build
from cairn.safety import canonical, scan, sha
from cairn.service import MemoryService
from cairn_continuity import Continuity
from cairn_continuity.handover import Receipt, bind

from .resolve import resolve

__all__ = ["Navigation", "search"]


class Navigation(Continuity):
    """Re-rank current imported facts. Keep all other evidence and mandatory rules."""

    def retrieve(self, query: str, scope: TrustedRetrievalScope) -> Evidence:
        base = LocalHistory.retrieve(self, query, scope)
        records = [r for r in scope.records if r.memory_id in self.history]
        self.decision, leads = resolve(
            self.directory, records, query, self.entries, self.receipt
        )
        for mid in self.history:
            self.hits.pop(mid, None)
        if self.decision != "DIRECT":
            return self.project(base, leads)
        # dsh's DIRECT protocol requires lexical evidence. Run a canonical
        # BM25 lookup on the very same scope and intersect with the validated
        # path, retaining non-history documents from the original query.
        (lead,) = leads
        key = lead.record.memory_id
        lexical = LocalHistory(root=self.directory, recover=self.recover)
        result = lexical.retrieve(lead.record.title, scope)
        selected = [d for d in result.documents if d["memory_id"] == key]
        if len(selected) != 1 or not lexical.hits.get(key):
            self.decision = "ABSENT"
            return self.project(base, [])
        (document,) = selected
        self.ranking = lexical.ranking
        self.hits[key] = lexical.hits[key]
        self.protected = {k: v for k, v in lexical.protected.items() if k == key}
        self.locators = {key: lead.lines[0]}
        self.calls.clear()
        self.narrow.clear()
        self.limited = False
        retained = [d for d in base.documents if d["memory_id"] not in self.history]
        retained.append(dict(document, content=", ".join(lead.lines)))
        self.matches = replace(base, documents=tuple(retained))
        return self.matches


def search(
    service: MemoryService,
    request: Recall,
    cwd: Path,
    *,
    profile: Profile,
    receipt: Receipt | None = None,
) -> dict[str, Any]:
    """Bind the decision to the approved turn and reuse the full authoritative pipeline."""
    root = cwd.resolve()
    scan(canonical(request))
    profile = Profile.model_validate_json(canonical(profile))
    profile.matches(request)
    require(not profile.reports, "INVALID_REQUEST")
    require((profile.turn.step == 1) == (profile.last is None), "INVALID_REQUEST")
    pins = profile.pins
    entries = _bound(service, request, root, pins)
    text = focus(request.task, request.intents)
    reader = Navigation(root, text, request, pins, entries)
    reader.receipt = bind(root, profile, receipt)
    result = _build(service, request, root, text, reader)
    info = result["memory"]
    require(info["head"] == pins.head, "VERSION_UNRESOLVED")
    require(info["revision"] == pins.revision, "REVISION_CONFLICT")
    require(_bound(service, request, root, pins) == entries, "SOURCE_UNVERIFIED")
    require(bind(root, profile, receipt) == reader.receipt, "SOURCE_UNVERIFIED")
    status = _retrieval("handoff", reader, pins.revision, info.get("degraded", []))
    positions = {item["id"]: i for i, item in enumerate(info["evidence"], 1)}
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
        display_sha256=sha(canonical(result["display"])),
    )
    if request.entry_limit is not None:
        status["entry_limit"] = request.entry_limit
    scan(canonical(status))
    return {"format": 2, **result, "retrieval": status}
