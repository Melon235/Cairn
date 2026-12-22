"""Bounded, version-checked optional reads for a dsh turn."""

from pathlib import Path
from typing import Any

from pydantic import Field

from .code import snapshot
from .context import TaskScope, matches_page, matches_record
from .dsh_history import HISTORY_TAG
from .errors import require
from .evidence import markdown
from .index_view import index_view
from .models import MANDATORY, Commit, Digest, Id, Model
from .pages import page_is_current, source_checker
from .safety import canonical, scan, sha
from .service import MemoryService


class DetailRequest(Model):
    revision: Commit
    snapshot: Digest
    scope: TaskScope = TaskScope()
    id: Id
    version: Digest
    section_id: Id | None = None
    offset: int = Field(default=0, ge=0, strict=True)


def read_detail(service: MemoryService, request: DetailRequest, cwd: Path) -> dict[str, Any]:
    require(cwd.resolve() == service.bound.repo, "PROJECT_NOT_BOUND")
    scan(canonical(request))
    state = service.read()
    require(state.revision == request.revision, "REVISION_CONFLICT")
    require(state.code.fingerprint == request.snapshot, "VERSION_UNRESOLVED")
    scope = request.scope
    view = index_view(service.bound, state)
    if request.section_id is not None:
        # index_view rejects stale sources, unpublished sections and changed references.
        require(request.id in view.pages, "NOT_FOUND")
        page = view.pages[request.id]
        require(page.page_version == request.version, "REVISION_CONFLICT")
        require(matches_page(page, scope, view.records, HISTORY_TAG))
        sections = [s for s in page.sections if s.section_id == request.section_id]
        require(len(sections) == 1, "NOT_FOUND")
        text = sections[0].body
    else:
        require(request.id in view.records, "NOT_FOUND")
        record = view.records[request.id]
        require(record.record_version == request.version, "REVISION_CONFLICT")
        require(matches_record(record, scope, HISTORY_TAG), "NOT_FOUND")
        text = markdown(record).decode()
    require(request.offset < len(text), "INVALID_REQUEST")
    # Bound the escaped UTF-8 JSON, preserving complete Unicode code points.
    data: dict[str, Any] = {
        "trust": "untrusted_evidence",
        "authority": False,
        "version": request.version,
        "offset": request.offset,
        "total": len(text),
        "next": None,
    }
    low, high = 1, min(len(text) - request.offset, 2048)
    while low < high:
        size = (low + high + 1) // 2
        stop = request.offset + size
        if len(canonical({**data, "text": text[request.offset : stop], "next": stop})) <= 2044:
            low = size
        else:
            high = size - 1
    stop = request.offset + low
    data.update(text=text[request.offset : stop], next=stop if stop < len(text) else None)
    require(len(canonical(data)) <= 2048, "INVALID_REQUEST")
    scan(canonical(data))
    current = service.read()
    require(current.revision == request.revision, "REVISION_CONFLICT")
    require(current.code.fingerprint == request.snapshot, "VERSION_UNRESOLVED")
    return data


class TraceItem(Model):
    ref: str = Field(pattern=r"^[REWD][1-9]\d{0,2}$")
    version: Digest
    section: Digest | None = None


class TraceLookup(Model):
    head: Commit
    revision: Commit
    items: tuple[TraceItem, ...] = Field(max_length=128)


def identify(service: MemoryService, request: TraceLookup, cwd: Path) -> dict[str, Any]:
    """Resolve names locally and explicitly. Never substitute a more recent version."""
    require(cwd.resolve() == service.bound.repo, "PROJECT_NOT_BOUND")
    require(len({i.ref for i in request.items}) == len(request.items))
    state = service.read()
    require(state.revision == request.revision, "REVISION_CONFLICT")
    require(state.code.head_commit == request.head, "VERSION_UNRESOLVED")
    view = index_view(service.bound, state)
    # A normal coding turn changes the fingerprint, hiding exact-snapshot
    # records from live retrieval. Resolve only their original titles, never
    # use them as current facts or expand an unrequested historical record.
    wanted = {entry.version for entry in request.items}
    eligible = dict(view.records)
    matches = source_checker(cwd, service.bound.project_id, request.head)
    for mid, prior in state.view.records.items():
        if (
            mid not in eligible
            and prior.lifecycle == "accepted"
            and prior.applicability.channel == "exact_code_snapshot"
            and prior.code_commit == request.head
            and prior.record_version in wanted
            and all(map(matches, prior.sources))
        ):
            eligible[mid] = prior
    records = {r.record_version: r for r in eligible.values()}
    pages = {
        page.page_version: page
        for wiki in state.wiki.values()
        if (page := wiki.published_page)
        and page.page_version in wanted
        and page_is_current(page, eligible, matches)
    }
    items = []
    for entry in request.items:
        label = entry.ref[0]
        info = dict(ref=entry.ref, version=entry.version)
        if entry.section:
            require(label in ("W", "D") and entry.version in pages, "NOT_FOUND")
            page = pages[entry.version]
            sections = [
                s
                for s in page.sections
                if sha(f"{entry.version}\0{s.section_id}".encode()) == entry.section
            ]
            require(len(sections) == 1, "NOT_FOUND")
            info.update(
                status="CURRENT" if page.page_id in view.pages else "SNAPSHOT_ONLY",
                id=page.page_id,
                title=page.title,
                section_id=sections[0].section_id,
                section_title=sections[0].title,
                kind="WIKI",
            )
        else:
            require(label != "W" and entry.version in records, "NOT_FOUND")
            record = records[entry.version]
            require((label == "R") == (record.kind in MANDATORY), "NOT_FOUND")
            info.update(
                id=record.memory_id,
                title=record.title,
                kind=record.kind,
                status="CURRENT" if record.memory_id in view.records else "SNAPSHOT_ONLY",
            )
        items.append(info)
    result = {"items": items, "authority": False, "trust": "untrusted_evidence"}
    scan(canonical(result))
    require(snapshot(cwd).fingerprint == state.code.fingerprint, "VERSION_UNRESOLVED")
    require(service.store.head() == request.revision, "REVISION_CONFLICT")
    return result
