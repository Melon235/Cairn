"""Turn bounded client operations into reviewed proposals or workspace facts."""

import os
from collections.abc import Callable
from uuid import uuid4

from pydantic import ValidationError

from .binding import Binding
from .changes import (
    ChangeRequest,
    CheckResult,
    LessonReview,
    Operation,
    Proposal,
    ReceiptCore,
    proposal_path,
    receipt_path,
)
from .code import verify_sources
from .errors import CairnError, require
from .models import Applicability, CodeSnapshot, Draft, MemoryRecord, Relation, Source, now
from .pages import (
    OperationReference,
    ProposalReference,
    ResolvedReference,
    WikiPage,
    WikiReference,
    WikiResult,
    WikiState,
    page_path,
    parse_page,
    source_checker,
)
from .safety import canonical, digest, scan
from .views import (
    MAIN,
    Files,
    Records,
    View,
    active,
    channel_records,
    record_path,
    validate_relations,
)


def verify_target(op: Operation, records: Records) -> MemoryRecord | None:
    if op.target_id is None:
        return None
    old = records.get(op.target_id)
    if old is None or old.record_version != op.expected_record_version:
        raise CairnError("REVISION_CONFLICT")
    if op.record:
        require(op.record.kind == old.kind, "INVALID_REQUEST")
    if op.op == "add_relation" and op.record:
        excluded = {"relations", "sources"}
        original = old.model_dump(include=set(Draft.model_fields) - excluded)
        supplied = {
            s.source_id: s.model_dump(exclude={"code_commit"}) for s in op.record.sources
        }
        require(
            op.record.model_dump(exclude=excluded) == original
            and all(
                supplied.get(s.source_id) == s.model_dump(exclude={"code_commit"})
                for s in old.sources
            )
            and set(op.record.relations) > {r for r in old.relations if r.type != "supersedes"},
            "INVALID_REQUEST",
        )
    return old


def preserved_sources(
    old: MemoryRecord | None, action: str, draft: Draft
) -> tuple[Source, ...]:
    """An edit may not reassign the evidence behind an approved replacement."""
    if not old or action not in {"revise", "add_relation"}:
        return ()
    ids = {sid for e in old.relations if e.type == "supersedes" for sid in e.source_ids}
    frozen = tuple(s for s in old.sources if s.source_id in ids)
    require(set(frozen) <= set(draft.sources), "SOURCE_UNVERIFIED")
    return old.sources if action == "add_relation" else frozen


def _record(
    bound: Binding,
    op: Operation,
    old: MemoryRecord | None,
    req: ChangeRequest,
    code: CodeSnapshot,
) -> MemoryRecord:
    identity = (
        "mem-" + uuid4().hex
        if old is None or op.op == "propose_supersession"
        else old.memory_id
    )
    draft = op.record
    if draft is None:
        assert old is not None
        draft = Draft.model_validate(old.model_dump(include=set(Draft.model_fields)))
    if op.op == "propose_supersession":
        assert old is not None
        edge = Relation(
            type="supersedes",
            target_id=old.memory_id,
            source_ids=tuple(s.source_id for s in draft.sources),
        )
        draft = draft.model_copy(update={"relations": (*draft.relations, edge)})
    elif old and op.op in {"revise", "add_relation"}:
        # Editing prose cannot erase a prior lifecycle transition.
        previous = tuple(e for e in old.relations if e.type == "supersedes")
        draft = draft.model_copy(update={"relations": (*draft.relations, *previous)})
    exact = draft.kind == "IMPLEMENTATION_FACT" or code.dirty and draft.kind == "LESSON"
    applicability = Applicability(
        channel="exact_code_snapshot" if exact else "workspace",
        snapshot=code.fingerprint if exact else None,
        workspace_id=bound.workspace_id,
    )
    eligible = (
        op.publish_to == "workspace"
        and draft.kind in {"IMPLEMENTATION_FACT", "LESSON"}
        and op.op in {"create", "revise"}
        and (not old or old.applicability.workspace_id == bound.workspace_id)
    )
    return MemoryRecord(
        **draft.model_dump(),
        memory_id=identity,
        lifecycle="accepted" if eligible else "proposed",
        validation_state="source_checked",
        applicability=applicability,
        change_id=req.change_id,
        created_at=now(),
        author=bound.actor,
        code_commit=code.head_commit,
    )


def _resolve_wiki_reference(
    ref: WikiReference,
    bound: Binding,
    code: CodeSnapshot,
    current: Records,
    proposals: dict[str, Proposal],
    operations: list[tuple[MemoryRecord, str | None]],
    source_matches: Callable[[Source], bool],
) -> ResolvedReference:
    proposal_id = None
    if isinstance(ref, OperationReference):
        require(0 <= ref.operation_index < len(operations), "INVALID_REQUEST")
        record, proposal_id = operations[ref.operation_index]
    elif isinstance(ref, ProposalReference):
        prop = proposals.get(ref.proposal_id)
        if (
            prop is None
            or prop.project_id != bound.project_id
            or prop.workspace_id != bound.workspace_id
            or prop.state != "pending"
            or prop.code_snapshot.fingerprint != code.fingerprint
        ):
            raise CairnError("SOURCE_UNVERIFIED")
        if prop.target_id is not None:
            base = current.get(prop.target_id)
            require(
                base is not None and base.record_version == prop.expected_record_version,
                "SOURCE_UNVERIFIED",
            )
        record, proposal_id = prop.record, prop.proposal_id
    else:
        accepted = current.get(ref.memory_id)
        if accepted is None or accepted.record_version != ref.record_version:
            raise CairnError("SOURCE_UNVERIFIED")
        record = accepted
    registered = {source.source_id: source for source in record.sources}
    require(set(ref.source_ids) <= registered.keys(), "SOURCE_UNVERIFIED")
    sources = tuple(registered[sid] for sid in ref.source_ids)
    require(all(source_matches(source) for source in sources), "SOURCE_UNVERIFIED")
    return ResolvedReference(
        memory_id=record.memory_id,
        record_version=record.record_version,
        sources=sources,
        proposal_id=proposal_id,
    )


def _wiki_files(
    bound: Binding,
    req: ChangeRequest,
    view: View,
    code: CodeSnapshot,
    files: Files,
    current: Records,
    operations: list[tuple[MemoryRecord, str | None]],
) -> tuple[Files, tuple[WikiResult, ...]]:
    source_matches = source_checker(bound.repo, bound.project_id, code.head_commit)
    output: Files = {}
    results: list[WikiResult] = []
    for change in req.wiki_changes:
        name = page_path(bound.workspace_id, change.page_id)
        stored = parse_page(name, files[name], bound.project_id) if name in files else None
        if change.op == "create":
            require(stored is None, "REVISION_CONFLICT")
        else:
            require(
                stored is not None
                and stored.latest.page_version == change.expected_page_version,
                "REVISION_CONFLICT",
            )
        references = tuple(
            _resolve_wiki_reference(
                ref, bound, code, current, view.proposals, operations, source_matches
            )
            for ref in change.references
        )
        pending = any(ref.proposal_id is not None for ref in references)
        try:
            page = WikiPage(
                project_id=bound.project_id,
                workspace_id=bound.workspace_id,
                page_id=change.page_id,
                title=change.title,
                kind=change.kind,
                scope=change.scope,
                sections=change.sections,
                references=references,
                publication_status="PENDING" if pending else "PUBLISHED",
                change_id=req.change_id,
                author=bound.actor,
                created_at=now(),
                code_commit=code.head_commit,
            )
        except ValidationError:
            raise CairnError("INVALID_REQUEST") from None
        retained = stored.published_page if stored is not None and pending else None
        output[name] = canonical(WikiState(latest=page, published=retained))
        results.append(
            WikiResult(
                page_id=page.page_id,
                page_version=page.page_version,
                publication_status=page.publication_status,
            )
        )
    return output, tuple(results)


def _lesson_reviews(
    req: ChangeRequest, current: Records, matches: Callable[[Source], bool]
) -> tuple[LessonReview, ...]:
    """Bind reports to the read version *before* applying any same-batch revisions."""
    evidence = {s.source_id: s for s in req.test_evidence}
    reviews = []
    for review in req.lesson_reviews:
        record = current.get(review.memory_id)
        if record is None or record.record_version != review.record_version:
            raise CairnError("REVISION_CONFLICT")
        plan = record.diagnosis.verification if record.diagnosis else None
        if not plan:
            raise CairnError("INVALID_REQUEST")
        require(all(matches(s) for s in record.sources), "SOURCE_UNVERIFIED")
        sources = {s.source_id: s for s in record.sources}
        reports = {r.check_id: r for r in review.results}
        require(reports.keys() <= {c.check_id for c in plan.checks}, "INVALID_REQUEST")
        results = []
        for check in plan.checks:
            result = reports.get(check.check_id)
            if result is None:
                result = CheckResult(
                    check_id=check.check_id, status="NOT_RUN", note="No result supplied."
                )
            if result.evidence_id:
                actual = evidence.get(result.evidence_id)
                if not actual or not check.test_source_id:
                    raise CairnError("SOURCE_UNVERIFIED")
                expected = sources[check.test_source_id]
                # Allow an unchanged test in a newer HEAD and request-local IDs.
                require(
                    (actual.path, actual.symbol, actual.content_sha256)
                    == (expected.path, expected.symbol, expected.content_sha256),
                    "SOURCE_UNVERIFIED",
                )
            results.append(result)
        reviews.append(review.model_copy(update={"results": tuple(results)}))
    return tuple(reviews)


def capture_files(
    bound: Binding, req: ChangeRequest, view: View, code: CodeSnapshot, files: Files
) -> tuple[Files, ReceiptCore]:
    scan(canonical(req))
    verify_sources(bound.repo, bound.project_id, code.head_commit, req.test_evidence)
    current = view.applicable(code)
    reviews = _lesson_reviews(
        req, current, source_checker(bound.repo, bound.project_id, code.head_commit)
    )
    output: Files = {}
    accepted: list[str] = []
    proposed: list[str] = []
    operation_results: list[tuple[MemoryRecord, str | None]] = []
    for op in req.operations:
        old = verify_target(op, current)
        if old and old.kind == "LESSON" and code.dirty:
            # An exact snapshot cannot replace a wider-lived lesson with the
            # same ID or retire it outside the snapshot's scope.
            require(old.applicability.channel == "exact_code_snapshot", "VERSION_UNRESOLVED")
        if op.record:
            keep = old if old and op.op == "add_relation" else None
            verify_sources(
                bound.repo,
                bound.project_id,
                code.head_commit,
                op.record.sources,
                preserved=preserved_sources(old, op.op, op.record),
            )
            for rel in op.record.relations:
                require(
                    rel.target_id in current or (keep and rel in keep.relations),
                    "SOURCE_UNVERIFIED",
                )
        record = _record(bound, op, old, req, code)
        if op.publish_to == "main":
            # A main proposal cannot rely on a private replacement of a main ID.
            for rel in record.relations:
                require(
                    view.records[rel.target_id].applicability.workspace_id is None,
                    "SCOPE_DENIED",
                )
        validate_relations({**view.records, record.memory_id: record}, pending=True)
        if record.lifecycle == "accepted":
            output[record_path(bound.prefix, record.memory_id)] = record.markdown()
            accepted.append(record.memory_id)
            operation_results.append((record, None))
        else:
            prop = Proposal(
                proposal_id="prop-" + uuid4().hex,
                project_id=bound.project_id,
                workspace_id=bound.workspace_id,
                base_revision=req.expected_memory_revision,
                code_snapshot=code,
                action=op.op,
                publish_to=op.publish_to,
                target_id=op.target_id,
                expected_record_version=op.expected_record_version,
                record=record,
            )
            output[proposal_path(prop.proposal_id)] = canonical(prop)
            proposed.append(prop.proposal_id)
            operation_results.append((record, prop.proposal_id))
    wiki_results: tuple[WikiResult, ...] = ()
    if req.wiki_changes:
        # Bind explicit references against the records that this capture will leave active.
        current.update(
            (r.memory_id, r) for r, proposal_id in operation_results if not proposal_id
        )
        pages, wiki_results = _wiki_files(
            bound, req, view, code, files, current, operation_results
        )
        output.update(pages)
    core = ReceiptCore(
        receipt_id="rcpt-" + uuid4().hex,
        project_id=bound.project_id,
        workspace_id=bound.workspace_id,
        change_id=req.change_id,
        key_digest=digest(req.idempotency_key),
        payload_hash=digest(req),
        code_snapshot=code,
        summary=req.summary,
        changed_paths=req.changed_paths,
        test_evidence=req.test_evidence,
        lesson_reviews=reviews,
        noop_reason=req.noop_reason,
        knowledge_effect="UPDATED"
        if accepted or any(result.publication_status == "PUBLISHED" for result in wiki_results)
        else "PROPOSED"
        if proposed or wiki_results
        else "NO_KNOWLEDGE_CHANGE",
        accepted_ids=tuple(accepted),
        proposal_ids=tuple(proposed),
        trace_id=uuid4().hex,
        created_at=now(),
        author=bound.actor,
        wiki_results=wiki_results,
    )
    output[receipt_path(req.idempotency_key)] = canonical(core)
    return output, core


def reviewed_files(
    bound: Binding,
    prop: Proposal,
    view: View,
    files: Files,
    code: CodeSnapshot,
    approve: bool,
    revision: str,
) -> Files:
    audit = {
        "actor": f"local-operator-{os.getuid()}",
        "at": now(),
        "proposal_digest": prop.proposal_digest,
        "expected_revision": revision,
        "decision": "approved" if approve else "rejected",
        "channel": prop.publish_to,
    }
    changes = {
        proposal_path(prop.proposal_id): canonical(
            prop.model_copy(update={"state": audit["decision"]})
        ),
        f"evidence/{prop.proposal_id}.json": canonical(audit),
    }
    if not approve:
        return changes
    require(not view.stale_main, "REBASE_REQUIRED")
    require(code.fingerprint == prop.code_snapshot.fingerprint, "VERSION_UNRESOLVED")
    main = prop.publish_to == "main"
    record = prop.record
    if main:
        require(not code.dirty and record.kind != "IMPLEMENTATION_FACT", "PROPOSAL_REQUIRED")
        require(record_path(bound.prefix, record.memory_id) not in files, "REBASE_REQUIRED")
    channel = MAIN if main else bound.prefix
    available = active(channel_records(files, MAIN), code) if main else view.applicable(code)
    old = available.get(prop.target_id) if prop.target_id else None
    if prop.target_id and (not old or old.record_version != prop.expected_record_version):
        raise CairnError("REVISION_CONFLICT")
    keep = old if prop.action == "add_relation" else None
    if prop.action != "deprecate_proposal":
        verify_sources(
            bound.repo,
            bound.project_id,
            code.head_commit,
            record.sources,
            preserved=preserved_sources(old, prop.action, record),
        )
        if record.kind in {"BUSINESS_RULE", "ENGINEERING_CONVENTION", "ARCHITECTURE_DECISION"}:
            require(
                any(
                    source.kind in {"design_document", "decision", "requirement"}
                    for source in record.sources
                ),
                "SOURCE_UNVERIFIED",
            )
    require(
        prop.action == "deprecate_proposal"
        or all(
            rel.target_id in available
            or (keep and rel in keep.relations)
            or (rel.type == "supersedes" and rel.target_id in view.records)
            for rel in record.relations
        ),
        "SOURCE_UNVERIFIED",
    )
    app = Applicability(channel="main") if main else record.applicability
    if prop.action in {"propose_supersession", "deprecate_proposal"}:
        assert prop.target_id
        previous = available[prop.target_id]
        state = "superseded" if prop.action == "propose_supersession" else "deprecated"
        retired = previous.model_copy(
            update={
                "lifecycle": state,
                "applicability": app,
                "storage_tier": "historical",
                "code_commit": code.head_commit,
                "change_id": record.change_id,
            }
        )
        changes[record_path(channel, previous.memory_id)] = retired.markdown()
        changes[f"{channel}/tombstones/{previous.memory_id}.json"] = canonical(
            {
                "state": state,
                "proposal_id": prop.proposal_id,
                "version": previous.record_version,
            }
        )
    if prop.action != "deprecate_proposal":
        approved = record.model_copy(update={"lifecycle": "accepted", "applicability": app})
        changes[record_path(channel, approved.memory_id)] = approved.markdown()
    return changes
