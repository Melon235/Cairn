import pytest

import cairn.service as service_module
from cairn.changes import ChangeRequest, receipt_path
from cairn.errors import CairnError
from cairn.git import git
from cairn.pages import WikiGet, page_path, parse_page

from .support import approve, create, draft, modify, request


def page(*refs, version=None, body="Reuse the batch ID across attempts.", page_id="retry"):
    return {
        "op": "create" if version is None else "update",
        "expected_page_version": version,
        "page_id": page_id,
        "title": "Retry protocol",
        "kind": "workflow",
        "scope": {"modules": ["ingestion"]},
        "sections": [
            {"section_id": "identity", "title": "Identity", "body": body},
            {"section_id": "attempt", "title": "Attempt", "body": "Each attempt is separate."},
        ],
        "references": list(refs),
    }


def record_ref(record):
    return {
        "memory_id": record.memory_id,
        "record_version": record.record_version,
        "source_ids": ["src"],
    }


def op_ref(index=0):
    return {"operation_index": index, "source_ids": ["src"]}


def proposal_ref(proposal_id):
    return {"proposal_id": proposal_id, "source_ids": ["src"]}


def accepted_rule(service):
    memory_id = approve(service, service.capture(create(service, "rule")))
    return service.read().view.records[memory_id]


def test_wiki_binds_batch_operation_and_replays_exact_result(service):
    accepted = draft(service, kind="LESSON", conditions=["For retryable batches"])
    req = request(
        service,
        "add-wiki",
        operations=[
            {"op": "create", "record": draft(service)},
            {"op": "create", "record": accepted},
        ],
        wiki_changes=[page(op_ref(1))],
    )
    initial = service.capture(req)
    (result,) = initial.wiki_results
    assert initial.knowledge_effect == "UPDATED"
    assert result.publication_status == "PUBLISHED" and result.index_status == "NOT_INDEXED"
    assert initial.proposal_ids
    state = service.read()
    record = state.view.records[initial.accepted_ids[0]]
    name = page_path(service.bound.workspace_id, "retry")
    authoritative = parse_page(name, state.files[name], service.bound.project_id)
    assert authoritative.latest.references[0].sources == record.sources

    fragment = service.wiki_get(
        WikiGet(page_id="retry", section_id="identity", page_version=result.page_version)
    )
    assert fragment["page"]["sections"] == [page(op_ref())["sections"][0]]
    assert fragment["page"]["references"][0]["record_version"] == record.record_version
    assert fragment["page"]["references"][0]["sources"][0] == record.sources[0].model_dump(
        mode="json"
    )
    assert fragment["current"] and not fragment["authority"]
    assert (
        fragment["trust"] == "untrusted_evidence" and fragment["index_status"] == "NOT_INDEXED"
    )
    assert (
        fragment["latest_page_version"]
        == result.page_version
        == fragment["page"]["page_version"]
    )
    for selector in (
        WikiGet(page_id="missing"),
        WikiGet(page_id="retry", section_id="missing"),
    ):
        with pytest.raises(CairnError, match="NOT_FOUND"):
            service.wiki_get(selector)

    unrelated = service.capture(request(service, "noop", noop_reason="Formatting only"))
    after = service.wiki_get(WikiGet(page_id="retry"))
    assert after["memory_revision"] == unrelated.memory_revision
    assert after["current"] and after["page"]["page_version"] == result.page_version
    replayed = service.capture(req)
    recovered = service.change_get("add-wiki")
    assert replayed.wiki_results == recovered.wiki_results == initial.wiki_results
    assert replayed.memory_revision == recovered.memory_revision == initial.memory_revision
    conflicting = req.model_dump(mode="json")
    conflicting["wiki_changes"][0]["sections"][0]["body"] = "A different payload."
    with pytest.raises(CairnError, match="IDEMPOTENCY_KEY_REUSED"):
        service.capture(ChangeRequest.model_validate(conflicting))
    assert service.store.head() == unrelated.memory_revision

    for stale_write in (page(record_ref(record)), page(record_ref(record), version="0" * 64)):
        with pytest.raises(CairnError, match="REVISION_CONFLICT"):
            service.capture(request(service, "conflict", wiki_changes=[stale_write]))
    update = service.capture(
        request(
            service,
            "update",
            wiki_changes=[
                page(
                    record_ref(record),
                    version=result.page_version,
                    body="Retain the existing ID.",
                )
            ],
        )
    )
    latest = service.wiki_get(WikiGet(page_id="retry"))["page"]
    assert latest["page_version"] == update.wiki_results[0].page_version != result.page_version
    assert latest["sections"][0]["body"] == "Retain the existing ID."
    assert latest["sections"][1] == after["page"]["sections"][1]
    with pytest.raises(CairnError, match="REVISION_CONFLICT"):
        service.wiki_get(WikiGet(page_id="retry", page_version=result.page_version))


def test_wiki_pending_needs_explicit_publication_after_review(service):
    rule = accepted_rule(service)
    base = service.capture(request(service, "published", wiki_changes=[page(record_ref(rule))]))
    original = base.wiki_results[0].page_version
    pending = service.capture(
        request(
            service,
            "proposal-and-draft",
            operations=[
                {"op": "create", "record": draft(service, title="Additional retry rule")}
            ],
            wiki_changes=[page(op_ref(), version=original, body="Proposed retry policy.")],
        )
    )
    proposal_id = pending.proposal_ids[0]
    draft_version = pending.wiki_results[0].page_version
    assert pending.knowledge_effect == "PROPOSED"
    assert pending.wiki_results[0].publication_status == "PENDING"
    first_draft = service.capture(
        request(
            service,
            "draft-only",
            wiki_changes=[page(proposal_ref(proposal_id), page_id="extra")],
        )
    )
    assert first_draft.knowledge_effect == "PROPOSED" and not first_draft.proposal_ids
    with pytest.raises(CairnError, match="NOT_FOUND"):
        service.wiki_get(WikiGet(page_id="extra"))

    published = service.wiki_get(WikiGet(page_id="retry"))
    assert published["page"]["page_version"] == original
    assert published["latest_page_version"] == draft_version and published["current"]
    latest = service.wiki_get(WikiGet(page_id="retry", view="latest"))
    assert not latest["current"] and latest["page"]["publication_status"] == "PENDING"
    assert latest["page"]["references"][0]["proposal_id"] == proposal_id
    with pytest.raises(CairnError, match="REVISION_CONFLICT"):
        service.capture(
            request(
                service, "not-latest", wiki_changes=[page(record_ref(rule), version=original)]
            )
        )

    approved_id = approve(service, pending)
    assert service.wiki_get(WikiGet(page_id="retry"))["page"] == published["page"]
    assert service.wiki_get(WikiGet(page_id="retry", view="latest"))["page"] == latest["page"]
    assert service.change_get("proposal-and-draft").wiki_results == pending.wiki_results
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        service.capture(
            request(
                service,
                "expired-proposal",
                wiki_changes=[page(proposal_ref(proposal_id), version=draft_version)],
            )
        )
    approved = service.read().view.records[approved_id]
    updated = service.capture(
        request(
            service,
            "explicit-publication",
            wiki_changes=[
                page(record_ref(approved), version=draft_version, body="Approved retry policy.")
            ],
        )
    )
    assert updated.knowledge_effect == "UPDATED"
    final = service.wiki_get(WikiGet(page_id="retry"))
    assert final["current"] and final["page"]["publication_status"] == "PUBLISHED"
    assert final["page"]["references"][0]["memory_id"] == approved_id


def test_wiki_rejected_proposal_leaves_noncurrent_editable_draft(service):
    pending = service.capture(create(service, "proposal"))
    proposal = service.proposal(pending.proposal_ids[0])
    initial = service.capture(
        request(service, "draft", wiki_changes=[page(proposal_ref(proposal.proposal_id))])
    )
    service.review(
        proposal.proposal_id, proposal.proposal_digest, service.store.head(), approve=False
    )
    latest = service.wiki_get(WikiGet(page_id="retry", view="latest"))
    assert (
        not latest["current"]
        and latest["page"]["page_version"] == initial.wiki_results[0].page_version
    )
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        service.capture(
            request(
                service,
                "new-draft",
                wiki_changes=[
                    page(
                        proposal_ref(proposal.proposal_id),
                        version=latest["latest_page_version"],
                    )
                ],
            )
        )
    rule = accepted_rule(service)
    replacement = service.capture(
        request(
            service,
            "rebind-draft",
            wiki_changes=[page(record_ref(rule), version=latest["latest_page_version"])],
        )
    )
    assert replacement.wiki_results[0].publication_status == "PUBLISHED"


def test_wiki_retirement_can_be_drafted_but_leaves_no_approved_reference(service):
    rule = accepted_rule(service)
    current = service.capture(request(service, "page", wiki_changes=[page(record_ref(rule))]))
    retirement = modify(service, rule, "retire-rule", op="deprecate_proposal").operations[0]
    retired = service.capture(
        request(
            service,
            "draft-retirement",
            operations=[retirement],
            wiki_changes=[
                page(
                    op_ref(),
                    version=current.wiki_results[0].page_version,
                    body="Proposed retirement.",
                )
            ],
        )
    )
    assert retired.knowledge_effect == "PROPOSED"
    assert service.wiki_get(WikiGet(page_id="retry"))["current"]
    approve(service, retired)
    with pytest.raises(CairnError, match="WIKI_STALE"):
        service.wiki_get(WikiGet(page_id="retry"))
    latest = service.wiki_get(WikiGet(page_id="retry", view="latest"))
    assert latest["page"]["publication_status"] == "PENDING" and not latest["current"]
    obsolete = service.read().view.records[rule.memory_id]
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        service.capture(
            request(
                service,
                "bind-retired",
                wiki_changes=[
                    page(record_ref(obsolete), version=latest["latest_page_version"])
                ],
            )
        )


def test_wiki_reads_stale_after_record_revision_and_rejects_stale_same_batch_link(service):
    initial = service.capture(
        create(service, "lesson", kind="LESSON", conditions=["During retry"])
    )
    old = service.read().view.records[initial.accepted_ids[0]]
    published = service.capture(request(service, "page", wiki_changes=[page(record_ref(old))]))
    version = published.wiki_results[0].page_version
    revision = modify(
        service, old, "revise", title="Revised retry", conditions=["During retry"]
    )
    before = service.store.head()
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        service.capture(
            request(
                service,
                "old-link",
                operations=revision.operations,
                wiki_changes=[page(record_ref(old), version=version)],
            )
        )
    assert service.store.head() == before and service.read().view.records[old.memory_id] == old

    service.capture(revision)
    with pytest.raises(CairnError, match="WIKI_STALE"):
        service.wiki_get(WikiGet(page_id="retry"))
    stale = service.wiki_get(WikiGet(page_id="retry", view="latest"))
    assert not stale["current"] and stale["page"]["page_version"] == version
    replacement = service.read().view.records[old.memory_id]
    revised = service.capture(
        request(
            service,
            "refresh-page",
            wiki_changes=[page(record_ref(replacement), version=version)],
        )
    )
    assert revised.wiki_results[0].publication_status == "PUBLISHED"
    assert service.wiki_get(WikiGet(page_id="retry"))["current"]


def test_wiki_compares_current_head_blob_against_bound_source(service, repo):
    rule = accepted_rule(service)
    original = service.capture(request(service, "page", wiki_changes=[page(record_ref(rule))]))
    version = original.wiki_results[0].page_version
    git(repo, "commit", "--allow-empty", "-qm", "unrelated code change")
    assert service.wiki_get(WikiGet(page_id="retry"))["current"]
    (repo / "design.md").write_text("The policy and quoted source changed.\n")
    assert service.wiki_get(WikiGet(page_id="retry"))["current"]  # The HEAD blob is unchanged.
    git(repo, "add", "design.md")
    git(repo, "commit", "-qm", "edit source")
    assert service.read().view.records[rule.memory_id] == rule
    with pytest.raises(CairnError, match="WIKI_STALE"):
        service.wiki_get(WikiGet(page_id="retry"))
    stale = service.wiki_get(WikiGet(page_id="retry", view="latest", page_version=version))
    assert (
        not stale["current"]
        and stale["page"]["references"][0]["sources"][0]["code_commit"] == rule.code_commit
    )
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        service.capture(
            request(
                service, "copy-stale", wiki_changes=[page(record_ref(rule), version=version)]
            )
        )


def test_wiki_validation_keeps_record_page_and_receipt_atomic(service):
    before = service.store.head()
    rule = draft(service)
    fake = "api_key" + "=" + "synthetic_test_credential"
    for invalid, code in (
        (page({"operation_index": 0, "source_ids": ["unknown"]}), "SOURCE_UNVERIFIED"),
        (page(op_ref(), body=fake), "SECRET_DETECTED"),
    ):
        with pytest.raises(CairnError, match=code):
            service.capture(
                request(
                    service,
                    "atomic",
                    operations=[{"op": "create", "record": rule}],
                    wiki_changes=[invalid],
                )
            )
    assert service.store.head() == before
    files = service.read().files
    assert page_path(service.bound.workspace_id, "retry") not in files
    assert receipt_path("atomic") not in files
    assert not service.read().view.proposals


@pytest.mark.parametrize("commit_during_read", [True, False])
def test_wiki_read_rechecks_code_snapshot_before_confirmation(
    service, repo, monkeypatch, commit_during_read
):
    service.capture(
        request(
            service,
            "fact-page",
            operations=[{"op": "create", "record": draft(service, kind="IMPLEMENTATION_FACT")}],
            wiki_changes=[page(op_ref())],
        )
    )
    evaluate = service_module.page_is_current

    def change_after_evaluation(*args):
        assert evaluate(*args)
        (repo / "design.md").write_text("New content during Wiki read.\n")
        if commit_during_read:
            git(repo, "add", "design.md")
            git(repo, "commit", "-qm", "edit during read")
        return True

    monkeypatch.setattr(service_module, "page_is_current", change_after_evaluation)
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        service.wiki_get(WikiGet(page_id="retry"))
