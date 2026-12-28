"""Explicitly selected reader for long engineering reports and versioned handovers."""

from dataclasses import replace
from pathlib import Path
from typing import Any

from cairn.dsh_recall import Recall, _retrieval
from cairn.dsh_search import LocalHistory, focus
from cairn.errors import require
from cairn.evidence import Evidence, TrustedRetrievalScope
from cairn.first_contact import Reader, _bound
from cairn.first_contact.bridge import Profile
from cairn.first_contact.select import select
from cairn.guided import _build
from cairn.guided.rank import Lead
from cairn.guided.words import hints
from cairn.safety import canonical, scan, sha
from cairn.service import MemoryService

from .handover import Receipt, bind, choose_prior, resume_only
from .reports import change_subject, choices, intent

__all__ = ["Continuity", "search"]


class Continuity(Reader):
    """Only rank imported, current definitions inside the scope granted by Cairn."""

    receipt: Receipt | None = None

    def project(self, base: Evidence, leads: list[Lead]) -> Evidence:
        self.ranking = "LOCAL_HANDOFF"
        self.protected.clear()
        self.locators.clear()
        self.calls.clear()
        self.narrow.clear()
        documents = [d for d in base.documents if d["memory_id"] not in self.history]
        for lead in leads[:3]:
            rec = lead.record
            self.hits[rec.memory_id] = [1]
            self.locators[rec.memory_id] = lead.lines[0]
            documents.append(
                dict(
                    memory_id=rec.memory_id,
                    record_version=rec.record_version,
                    content=", ".join(lead.lines),
                    ordering=self.ranking,
                )
            )
        self.limited = len(leads) > 3
        self.matches = replace(base, documents=tuple(documents))
        return self.matches

    def retrieve(self, query: str, scope: TrustedRetrievalScope) -> Evidence:
        # The host validated the prior separately. Explicit paths must perform an
        # independent current lookup, without inheriting a previous version bonus.
        change = change_subject(query)
        subject = query if change is None else change
        if self.direct:
            self.decision = "DIRECT"
            return LocalHistory.retrieve(self, subject, scope)
        job = intent(subject)
        if not (
            change is not None
            or job.excluded
            or job.report
            or job.names
            or self.receipt
            or resume_only(query)
        ):
            return super().retrieve(query, scope)
        base = LocalHistory.retrieve(self, query, scope)
        records = [r for r in scope.records if r.memory_id in self.history]
        if job.excluded or job.report or job.names:
            self.decision, selected = choices(self.directory, records, job, self.entries)
        elif change is not None:
            # Scope, signed task and mandatory rules still come from the full request.
            # A fresh subject must not inherit the earlier declaration or its aliases.
            if not subject or resume_only(subject):
                self.decision, selected = "ABSENT", []
            else:
                aliases = hints(subject)
                if len(aliases) + 1 + len(subject) > 32768:
                    aliases = ""
                self.decision, selected = select(
                    self.directory, records, subject, aliases, frozenset(), self.entries
                )
        else:
            now = select(
                self.directory, records, query, self.aliases, frozenset(), self.entries
            )
            self.decision, selected = choose_prior(
                self.directory, records, query, self.receipt, now
            )
        return self.project(base, selected)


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
    reader = Continuity(root, text, request, pins, entries)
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
