"""Opt-in report ordering, after all original path, handoff and scope decisions."""

from pathlib import Path
from typing import Any

from cairn.dsh_recall import Recall, _retrieval
from cairn.dsh_search import focus
from cairn.errors import require
from cairn.evidence import Evidence, TrustedRetrievalScope
from cairn.first_contact import _bound
from cairn.first_contact.bridge import Profile
from cairn.guided import _build
from cairn.safety import canonical, scan, sha
from cairn.service import MemoryService
from cairn_continuity.handover import Receipt, bind
from cairn_navigation import Navigation

from .ranking import report

__all__ = ["Reports", "search"]


class Reports(Navigation):
    """Only replace the order and locators of project history in a report."""

    def retrieve(self, query: str, scope: TrustedRetrievalScope) -> Evidence:
        base = super().retrieve(query, scope)
        if self.decision != "REPORT":
            return base
        records = [r for r in scope.records if r.memory_id in self.history]
        leads = report(self.directory, records, query)
        if not leads:
            self.decision = "ABSENT"
        for mid in self.history:
            self.hits.pop(mid, None)
        return self.project(base, leads)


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
    reader = Reports(root, text, request, pins, entries)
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
