"""First-step dsh recall with local ranking and bounded, versioned evidence."""

import os
from pathlib import Path
from typing import Any

from pydantic import Field, StrictBool

from . import atlas
from .atlas_session import WorkerSession
from .checks import CheckTarget, TestLocator, working_digest
from .code import snapshot
from .context import ContextPack, ContextRequest, QueryService, TaskScope
from .dsh_delivery import MAX_EXTRA, common_change, revisions, verified_locator
from .dsh_display import Budget
from .dsh_history import HISTORY_TAG
from .dsh_search import HistoryTerms, LocalHistory, display, focus
from .dsh_search import terms as terms
from .entrypoints import locate
from .errors import require
from .evidence import AtlasEvidence
from .models import MANDATORY, Model, RelativePath, Source, Text
from .regressions import assertion_location
from .safety import canonical, scan
from .service import MemoryService


class Recall(Model):
    task: Text
    scope: TaskScope = TaskScope()
    intents: tuple[Text, ...] = Field(default=(), max_length=6)
    details: StrictBool = False
    check_root: RelativePath | None = None
    minimum: tuple[CheckTarget, ...] = Field(default=(), max_length=8)
    max_bytes: int = Field(default=3800, ge=512, le=8192, strict=True)
    entry_limit: int | None = Field(default=None, ge=0, le=8, strict=True)


def _minimum(request: Recall, root: Path) -> list[dict[str, Any]]:
    """The caller fixes this set before retrieval. Never import a prior pass."""
    require(len({t.key for t in request.minimum}) == len(request.minimum))
    targets = []
    for target in request.minimum:
        test = target.test
        ok = working_digest(root / test.path) == test.content_sha256
        targets.append(
            {
                "key": target.key,
                **test.model_dump(mode="json"),
                "expected_count": len(target.expected_cases),
                "action": "RUN" if ok else "REVIEW_SOURCE",
                "status": "NOT_RUN",
            }
        )
    return targets


def _locators(record: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    plan = (record.get("diagnosis") or {}).get("verification")
    if not plan:
        return []
    sources = {s["source_id"]: s for s in record["sources"]}
    out = []
    for check in plan["checks"]:
        if not check.get("runner"):
            continue
        source = sources[check["test_source_id"]]
        test = TestLocator(
            runner=check["runner"],
            path=source["path"],
            symbol=source["symbol"],
            content_sha256=source["content_sha256"],
        )
        locator = {
            "check_id": check["check_id"],
            **test.model_dump(mode="json"),
            "action": "VERIFY"
            if working_digest(root / test.path) == test.content_sha256
            else "REVIEW_SOURCE",
        }
        if example := assertion_location(root, test):
            locator["assertion_line"] = example.line
        out.append(locator)
    return out


def _note(record: dict[str, Any], text: str, root: Path) -> dict[str, Any]:
    data = {
        "id": record["memory_id"],
        "version": record["record_version"],
        "kind": record["kind"],
        "title": record["title"],
        "text": text,
        "sources": list(dict.fromkeys(s["path"] for s in record["sources"])),
    }
    for key in ("conditions", "exceptions", "diagnosis"):
        if record.get(key):
            data[key] = record[key]
    if record.get("diagnosis"):
        cause = record["diagnosis"]["cause_source_id"]
        source = next(s for s in record["sources"] if s["source_id"] == cause)
        data["cause"] = {
            "path": source["path"],
            "symbol": source.get("symbol"),
            "current": working_digest(root / source["path"]) == source["content_sha256"],
        }
        if plan := record["diagnosis"].get("verification"):
            gaps = [entry["check_id"] for entry in plan["checks"] if entry.get("gap")]
            if gaps:
                data["add_regression"] = gaps
    if tests := _locators(record, root):
        data["tests"] = tests
    if record["kind"] in MANDATORY:
        data.update(scope=record["scope"], validation=record["validation_state"])
    return data


Key = tuple[str, str]


def _key(record: dict[str, Any]) -> Key:
    return record["memory_id"], record["record_version"]


def _assemble(
    pack: ContextPack,
    local: LocalHistory,
    info: dict[str, Any],
    root: Path,
    budget: Budget,
    request: Recall,
) -> None:
    """Admit a section or link together with every required source, or none of them."""
    active = {
        _key(r): r
        for r in pack.decisions + pack.implementation_facts + pack.lessons + pack.concepts
    }
    docs = {_key(doc): doc for doc in local.matches.documents}
    refs = {(r["id"], r["version"]): f"R{i}" for i, r in enumerate(info["rules"], 1)}
    seen: set[str] = set()
    duplicates: set[Key] = set()
    limit = request.entry_limit if request.entry_limit is not None else 8
    visible_changes: dict[str, str] = {}
    source_changes: dict[str, str] = {}

    def admit(
        keys: list[Key],
        *,
        section: dict[str, Any] | None = None,
        link: dict[str, Any] | None = None,
        locator: str | None = None,
        shared_with: str | None = None,
        shared_revision: str | None = None,
    ) -> None:
        pending: dict[Key, dict[str, Any]] = {}
        labels = refs.copy()
        commits = seen.copy()
        changes: dict[str, str] = {}
        for key in keys:
            if key in labels:
                continue
            capacity = limit if locator else min(limit, 6)
            if key not in active or len(info["evidence"]) + len(pending) >= capacity:
                return
            body = docs[key]["content"] if key in docs else active[key]["body"]
            if locator:
                body = locator
            elif key[0] in local.bridges:
                # A real section or relation can cite this record normally.
                if not (section or link):
                    return
                body = active[key]["body"]
            if key[0] in local.history:
                # Link-only history has not been excerpted. Put the exact
                # cause first instead of dumping arbitrary lines from the file.
                if link and key not in docs and keys[0] in refs:
                    causes = [e["cause"] for e in info["evidence"] if "cause" in e]
                    anchors = {
                        c["symbol"]
                        for c in causes
                        if c["path"] == active[key]["title"] and c.get("current")
                    }
                    body = "\n".join(
                        line for line in body.splitlines() if line.partition(":")[0] in anchors
                    )
                snippet, added = display(body, commits)
                if not snippet and body and not (section or link):
                    if all(line.partition(" ")[0] in seen for line in body.splitlines()):
                        duplicates.add(key)
                    return
                if not snippet and not (section or link):
                    return
                if not locator and local.hits.get(key[0]):
                    changes.update({rev: key[0] for rev in added})
                body = snippet
                commits.update(added)
            note = _note(active[key], body, root)
            if locator:
                note["locator_only"] = True
                if shared_with:
                    note["shared_with"] = shared_with
                    if shared_revision:
                        note["shared_revision"] = shared_revision[:12]
            if (call := local.calls.get(key[0])) and call.locator in body:
                note["static_call"] = {"name": call.target, "line": call.line}
            budget.labels(note.get("tests", []))
            if key in docs:
                note["intents"] = local.hits[key[0]]
            if key[0] in local.prior:
                note["atlas_rank"] = local.prior[key[0]]
            pending[key] = note
            labels[key] = "E" + str(len(info["evidence"]) + len(pending))
        candidate = {**info, "evidence": [*info["evidence"], *pending.values()]}
        if locator:
            candidate["partial"] = True
        if section:
            identity = (section["page_id"], section["page_version"], section["section_id"])
            if identity in local.page_prior:
                section = {**section, "atlas_rank": local.page_prior[identity]}
            candidate["wiki"] = [*info["wiki"], section]
        if link:
            anchor = labels[keys[0]]
            neighbor = labels[keys[1]]
            source, target = (
                (anchor, neighbor) if link["origin"] == keys[0][0] else (neighbor, anchor)
            )
            edge = link["relation"]
            candidate["links"] = [
                *info.get("links", []),
                {
                    "from": source,
                    "to": target,
                    "type": edge["type"],
                    "source_ids": edge["source_ids"],
                },
            ]
        if budget.fits(candidate):
            info.update(candidate)
            refs.update(labels)
            seen.update(commits)
            for key, added_note in pending.items():
                if (
                    key[0] in local.history
                    and local.hits.get(key[0])
                    and not added_note.get("locator_only")
                    and added_note["text"]
                ):
                    for rev in revisions(active[key]["body"]):
                        source_changes.setdefault(rev, labels[key])
                for rev, mid in changes.items():
                    if key[0] == mid:
                        visible_changes[rev] = labels[key]

    # Reserve the first risk and first implementation lead before filling
    # further slots. A Wiki hit can supply a source with zero lexical overlap.
    for kind in ("LESSON", "IMPLEMENTATION_FACT"):
        first = next((k for k in docs if k in active and active[k]["kind"] == kind), None)
        if first:
            admit([first])
            if (
                budget.host
                and request.details
                and first not in refs
                and first[0] in local.protected
            ):
                admit([first], locator=local.locators[first[0]])
    # Keep the runnable locator beside its cause. Prefer a page of a source
    # already selected to a second large source plus another page.
    pages = sorted(
        pack.wiki_context, key=lambda s: any(_key(r) not in refs for r in s["references"])
    )
    for section in pages[:1]:
        admit([_key(r) for r in section["references"]], section=section)
    _navigation(pack, request, root, info, budget)
    remaining = []
    for link in pack.related_implementations_and_tests:
        anchor = (link["anchor_id"], link["anchor_version"])
        if anchor in refs and len(info.get("links", [])) < 3:
            admit([anchor, _key(link)], link=link)
        else:
            remaining.append(link)
    # A ranked implementation independently corroborated by another
    # retrieved source is stronger than a standalone incidental word match.
    corroborated = {_key(link) for link in pack.related_implementations_and_tests}

    def priority(key: Key) -> int:
        if key[0] in local.protected:
            return -1
        if key in corroborated and (
            key[0] in local.prior or len(local.hits.get(key[0], [])) > 1
        ):
            return 0
        if (
            key in active
            and active[key]["kind"] == "LESSON"
            and any(e["kind"] == "LESSON" for e in info["evidence"])
        ):
            return 2
        return 1

    for key in sorted(docs, key=priority):
        if key in refs or key not in active or key[0] in local.bridges:
            continue
        compact = budget.host and request.details
        locator = local.locators.get(key[0]) if compact else None
        if locator and sum(e["kind"] == "IMPLEMENTATION_FACT" for e in info["evidence"]) >= 3:
            admit([key], locator=locator)
            continue
        if compact and len(info["evidence"]) >= 4 and not locator:
            # Leave recovery handles instead of filling every last byte with
            # marginal implementation excerpts that recur on every request.
            if len(canonical(budget.view(info))) >= budget.limit * 0.70:
                continue
        admit([key])
        if locator and key not in refs:
            admit([key], locator=locator)
    for section in pages[1:]:
        admit([_key(r) for r in section["references"]], section=section)
    for link in remaining:
        anchor = (link["anchor_id"], link["anchor_version"])
        if anchor in refs and len(info.get("links", [])) < 3:
            admit([anchor, _key(link)], link=link)
    if budget.host and request.details and local.recover:
        # Spend only unused capacity, after hard rules, Wiki dependencies,
        # lessons, links and the ordinary six leads. Never evict an admitted item.
        recovered = 0
        for key in sorted(docs, key=lambda k: local.prior.get(k[0], 6)):
            if len(info["evidence"]) >= limit or recovered >= MAX_EXTRA:
                break
            mid = key[0]
            if key in refs or key not in active or mid not in local.history:
                continue
            doc = docs[key]
            bridge = mid in local.bridges
            text = active[key]["body"] if bridge else doc["content"]
            shared = common_change(
                text,
                source_changes if bridge else visible_changes,
                local.narrow,
                require_all=not bridge,
            )
            shared_revision = shared[1] if shared and shared[1] not in visible_changes else None
            # Mere co-occurrence in one broad change and title-only matches
            # must not consume the two recovery slots.
            same = bridge or bool(revisions(text) and not display(text, seen)[0])
            prior = local.prior.get(mid)
            if same:
                if not shared:
                    if prior:
                        local.flow[prior - 1]["state"] = "DUPLICATE"
                    continue
            elif not prior:
                continue
            locator = verified_locator(root, active[key], text, local.verifier)
            if not locator:
                if prior:
                    local.flow[prior - 1]["state"] = "NO_LOCATOR"
                continue
            admit(
                [key],
                locator=locator,
                shared_with=shared[0] if same and shared else None,
                shared_revision=shared_revision if same else None,
            )
            recovered += int(key in refs)
    for entry in info["evidence"] + info["wiki"]:
        if pos := entry.get("atlas_rank"):
            local.flow[pos - 1]["state"] = (
                "SHARED"
                if entry.get("shared_with")
                else "LOCATOR"
                if entry.get("locator_only")
                else "VISIBLE"
            )
    info["partial"] |= (
        not docs.keys() <= refs.keys() | duplicates
        or len(info["wiki"]) < len(local.matches.wiki)
        or len(info.get("links", [])) < len(pack.related_implementations_and_tests)
        or bool(pack.coverage.relation_omitted)
    )
    if "snapshot" in info and info["partial"] and request.entry_limit is None:
        # A long section is discoverable only with its original sources present.
        offers = [
            {
                "kind": "WIKI",
                "id": s["page_id"],
                "version": s["page_version"],
                "section_id": s["section_id"],
                "title": s["section_title"][:56],
            }
            for s in pack.wiki_context
            if not any(
                s["page_id"] == w["page_id"] and s["section_id"] == w["section_id"]
                for w in info["wiki"]
            )
            and all(_key(r) in refs for r in s["references"])
        ]
        offers.extend(
            {
                "kind": active[k]["kind"],
                "id": k[0],
                "version": k[1],
                "title": active[k]["title"][:56],
            }
            for k in docs
            if k in active
            and k not in refs
            and k not in duplicates
            and k[0] not in local.bridges
        )
        for offer in offers:
            more = [*info.get("more", []), offer]
            if budget.fits({**info, "more": more}):
                info["more"] = more
            if len(info.get("more", [])) >= 3:
                break


def _navigation(
    pack: ContextPack, request: Recall, root: Path, info: dict[str, Any], budget: Budget
) -> None:
    """Use Cairn's handoff locator only for admitted causes or host-provided paths."""
    included = {entry["id"] for entry in info["evidence"]}
    causes = tuple(
        Source.model_validate(s)
        for lesson in pack.lessons
        if lesson["memory_id"] in included and lesson.get("diagnosis")
        for s in lesson["sources"]
        if s["source_id"] == lesson["diagnosis"]["cause_source_id"]
    )
    roots = request.scope.paths or tuple(dict.fromkeys(s.path for s in causes))
    if not roots or not (causes or request.minimum):
        return
    tests = tuple(
        t.test
        for t, row in zip(request.minimum, info.get("minimum", ()), strict=True)
        if row["action"] == "RUN"
    )
    nav = locate(root, request.task, roots[:8], causes, tests)
    info["partial"] |= nav.incomplete or len(roots) > 8 or bool(nav.omitted)
    for entry in nav.entries:
        entries = [*info.get("entries", []), entry.model_dump(exclude={"content_sha256"})]
        if len(entries) > 3 or not budget.fits({**info, "entries": entries}):
            info["partial"] = True
            break
        info["entries"] = entries


def _retrieval(
    mode: str, local: LocalHistory, revision: str, reasons: list[str]
) -> dict[str, Any]:
    """Count verified Atlas parents before local fusion. Hits are branch totals, not sums."""
    result = local.semantic
    docs = result.documents
    first = docs[0] if docs else {}
    dense = first.get("dense_hits", 0)
    order = first.get("ordering", "NONE")
    # The adapter attaches the highest-ranked child scores to each parent.
    # A missing channel on that child says nothing about its siblings.
    channels = [
        {
            "dense": doc["scores"].get("dense_score") is not None,
            "bm25": doc["scores"].get("bm25_score") is not None,
            "reranked": doc["scores"].get("rerank_score") is not None,
        }
        for doc in docs
    ]
    scored = sum(c["reranked"] for c in channels)
    current = result.indexed_revision == revision and not reasons
    if mode == "vector":
        require(
            current
            and result.mode == "STRUCTURED+DENSE"
            and result.rerank_trace is None
            and order == "DENSE"
            and dense > 0
            and not first.get("bm25_hits")
            and not scored
            and all(c["dense"] and not c["bm25"] for c in channels),
            "INDEX_UNAVAILABLE",
        )
    if mode == "atlas-required":
        require(
            current
            and result.mode == "STRUCTURED+HYBRID"
            and result.rerank_trace is None
            and order == "RERANKER"
            and dense > 0
            and scored > 0,
            "INDEX_UNAVAILABLE",
        )
    return {
        "requested": mode,
        "current": current,
        "ordering": order,
        "dense_hits": dense,
        "bm25_hits": first.get("bm25_hits", 0),
        "parents": len(docs),
        "parent_channels": channels,
        "scored": scored,
        "reasons": reasons,
    }


def recall(
    service: MemoryService,
    request: Recall,
    cwd: Path,
    *,
    atlas_local: bool = False,
    retrieval: str | None = None,
    host_json: bool = False,
    session: WorkerSession | None = None,
    cache: HistoryTerms | None = None,
) -> dict[str, Any]:
    require(cwd.resolve() == service.bound.repo, "PROJECT_NOT_BOUND")
    scan(canonical(request))
    mode = retrieval or ("atlas-local" if atlas_local else "lexical")
    require(
        mode in {"auto", "vector", "atlas-local", "atlas-required", "lexical"},
        "INVALID_REQUEST",
    )
    available = atlas.configured()
    if mode in {"vector", "atlas-required"}:
        require(available, "INDEX_UNAVAILABLE")
    use_atlas = mode in {"vector", "atlas-local", "atlas-required"} or (
        mode == "auto" and available
    )
    reader = (
        AtlasEvidence(
            service.db, session=session, allow_llm=False, vector_only=mode in {"auto", "vector"}
        )
        if use_atlas
        else None
    )
    focused = focus(request.task, request.intents)
    local = LocalHistory(
        request.intents, reader, cwd, cache, recover=host_json and request.details
    )
    query = QueryService(service, local)
    query.relations = True
    pack = query.context(
        ContextRequest(
            task=focused,
            phase="implement",
            scope=request.scope,
            token_budget=96000,
        ),
        ranked_only=True,
        imported=HISTORY_TAG,
    )
    require(not pack.error_code, pack.error_code or "MEMORY_NOT_READY")
    require(not pack.coverage.unresolved_scope_count and not pack.conflicts, "MEMORY_NOT_READY")
    rules = []
    for r in pack.mandatory_constraints:
        require(r.get("source_status") != "NEEDS_REVIEW", "SOURCE_UNVERIFIED")
        rules.append(_note(r, r["body"], cwd))
    info: dict[str, Any] = {
        "project": pack.project_id,
        "head": pack.code_snapshot.head_commit,
        "revision": pack.memory_revision,
        "ranking": local.ranking,
        "partial": False,
        "rules": rules,
        "evidence": [],
        "wiki": [],
    }
    if request.details:
        info["snapshot"] = pack.code_snapshot.fingerprint
    reasons = list(pack.degradation_reasons)
    if mode == "auto" and not available:
        partial = any(os.environ.get(key) for key in atlas.VARIABLES)
        reasons.append("ATLAS_CONFIG_INCOMPLETE" if partial else "ATLAS_NOT_CONFIGURED")
    if use_atlas and not local.semantic.documents and not reasons:
        reasons.append("INSUFFICIENT_EVIDENCE")
    status = _retrieval(mode, local, pack.memory_revision, reasons)
    if use_atlas or reasons:
        info["indexed"] = pack.indexed_memory_revision
        info["degraded"] = reasons
    budget = Budget(request.max_bytes, host_json, request.check_root)
    if request.minimum:
        info["minimum"] = _minimum(request, cwd)
        budget.labels(info["minimum"])
    require(budget.fits(info), "MANDATORY_CONTEXT_OVERFLOW")
    _assemble(pack, local, info, cwd, budget, request.model_copy(update={"task": focused}))
    require(budget.fits(info), "MANDATORY_CONTEXT_OVERFLOW")
    scan(canonical(info))
    require(snapshot(cwd).fingerprint == pack.code_snapshot.fingerprint, "VERSION_UNRESOLVED")
    require(service.store.head() == pack.memory_revision, "REVISION_CONFLICT")
    if not host_json:
        return info
    if local.semantic.retrieval_timings is not None:
        status["timings"] = local.semantic.retrieval_timings.model_dump(mode="json")
    status["parent_flow"] = local.flow
    if request.entry_limit is not None:
        status["entry_limit"] = request.entry_limit
    # Zero means the protected candidate could not be admitted, e.g. a
    # mandatory source, Wiki dependency or the caller's cap took precedence.
    positions = {e["id"]: i for i, e in enumerate(info["evidence"], 1)}
    status["lexical_protection"] = [
        {"reason": reason, "position": positions.get(mid, 0)}
        for mid, reason in local.protected.items()
    ]
    status["task_bytes"] = len(request.task.encode())
    status["query_bytes"] = len(focused.encode())
    status["admitted"] = sum("atlas_rank" in entry for entry in info["evidence"] + info["wiki"])
    visible = budget.view(info)
    scan(canonical(visible))
    return {"format": 2, "memory": info, "retrieval": status, "display": visible}
