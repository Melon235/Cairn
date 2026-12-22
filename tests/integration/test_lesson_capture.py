"""Grounded fault lessons use the ordinary approval, CAS and source checks."""

import pytest

from cairn.code import source_digest
from cairn.context import ContextRequest, GetRequest, QueryService
from cairn.errors import CairnError
from cairn.evidence import sync
from cairn.git import commit, git

from .support import approve, create, modify
from .test_index import adapter as adapter


@pytest.fixture
def grounded(repo):
    (repo / "batch.py").write_text("def retry(batch_id): return batch_id\n")
    (repo / "test_batch.py").write_text("from batch import retry\nassert retry(7) == 7\n")
    git(repo, "add", "batch.py", "test_batch.py")
    git(repo, "commit", "-qm", "Keep identity")
    head = commit(repo)
    sources = [
        dict(
            repo="shop",
            path=path,
            source_id=kind,
            kind=kind,
            code_commit=head,
            content_sha256=source_digest(repo, head, path),
        )
        for kind, path in (("code", "batch.py"), ("test", "test_batch.py"))
    ]
    return dict(
        conditions=["Lost acknowledgement"],
        exceptions=["New batch"],
        sources=sources,
        diagnosis=dict(
            symptom="Duplicate batches",
            cause="New ID on retry",
            regression="Retry keeps the old ID",
            cause_source_id="code",
            test_source_id="test",
        ),
    )


def test_review_revise_and_retire_after_source_change(service, repo, grounded, adapter):
    proposed = service.capture(create(service, kind="LESSON", publish_to="main", **grounded))
    req = ContextRequest(task="lost acknowledgement", phase="implement", token_budget=20000)
    q = QueryService(service)
    assert not proposed.accepted_ids and not q.context(req).lessons
    mid = approve(service, proposed)
    state = service.status()
    service.rebase(state["memory_revision"], state["code_snapshot"]["head_commit"])
    old = service.read().view.records[mid]
    assert q.context(req).lessons[0]["diagnosis"] == grounded["diagnosis"]
    grounded["diagnosis"]["cause"] = "Allocating a different input ID on retry"
    approved = service.capture(modify(service, old, "update", publish_to="main", **grounded))
    assert approved.proposal_ids and not approved.accepted_ids
    approve(service, approved)
    state = service.status()
    service.rebase(state["memory_revision"], state["code_snapshot"]["head_commit"])
    with pytest.raises(CairnError, match="REVISION_CONFLICT"):
        service.capture(modify(service, old, "lost", publish_to="main", **grounded))
    sync(service)
    fresh = q.context(req)
    (lesson,) = fresh.lessons
    assert lesson["record_version"] != old.record_version
    assert lesson["diagnosis"] == grounded["diagnosis"]
    assert len(fresh.supporting_documents) == 1
    # The parent cannot bypass the conditions/diagnosis when the record won't fit.
    tiny = q.context(req.model_copy(update={"token_budget": 1200}))
    assert not tiny.lessons and not tiny.supporting_documents
    (repo / "test_batch.py").write_text("# Change test contract\n")
    git(repo, "commit", "-qam", "Withdraw regression check")
    stale = q.context(req)
    assert not stale.lessons and not stale.supporting_documents
    assert stale.stale_references == [
        dict(memory_id=mid, source_id="test", reason="SOURCE_MOVED_OR_CHANGED")
    ]
    assert q.get(GetRequest(memory_id=mid))["source_status"] == "NEEDS_REVIEW"


def test_invalid_test_hash_and_changed_payload_never_reuse_receipt(service, grounded):
    initial = service.store.head()
    test = grounded["sources"][1]
    good = test["content_sha256"]
    test["content_sha256"] = "0" * 64
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        service.capture(create(service, kind="LESSON", **grounded))
    assert service.store.head() == initial
    test["content_sha256"] = good
    req = create(service, kind="LESSON", **grounded)
    saved = service.capture(req)
    assert service.capture(req) == saved
    grounded["diagnosis"]["cause"] = "Another cause"
    with pytest.raises(CairnError, match="IDEMPOTENCY_KEY_REUSED"):
        service.capture(create(service, kind="LESSON", **grounded))
    assert service.store.head() == saved.memory_revision
