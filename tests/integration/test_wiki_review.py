"""Status should direct an author to affected pages only, without exposing drafts."""

from cairn.git import git
from cairn.pages import WikiGet

from .support import approve, create, modify, request
from .test_pages import accepted_rule, page, proposal_ref, record_ref


def test_pending_and_superseded_references_require_local_review(service):
    rule = accepted_rule(service)
    initial = service.capture(request(service, "guide", wiki_changes=[page(record_ref(rule))]))
    assert service.status()["wiki"]["needs_review"] == 0
    waiting = service.capture(
        modify(service, rule, "proposal", "propose_supersession", body="Need new batch rule.")
    )
    update = page(
        proposal_ref(waiting.proposal_ids[0]),
        version=initial.wiki_results[0].page_version,
        body="Draft cannot grant authority",
    )
    saved = service.capture(request(service, "pending", wiki_changes=[update]))
    state = service.status()["wiki"]
    assert state["needs_review"] == 1 and "Draft cannot" not in str(state)
    assert state["items"][0]["review_reasons"] == ["PENDING_REFERENCES"]
    assert state["items"][0]["published_page_version"] == initial.wiki_results[0].page_version
    assert state["items"][0]["latest_page_version"] == saved.wiki_results[0].page_version
    fresh = approve(service, waiting)
    after = service.status()["wiki"]
    assert after["items"][0]["review_reasons"] == [
        "SOURCE_OR_RECORD_CHANGED",
        "PENDING_REFERENCES",
    ]
    author = service.wiki_get(WikiGet(page_id="retry", view="latest"))
    assert not author["current"]
    repair = page(
        record_ref(service.read().view.records[fresh]), version=author["latest_page_version"]
    )
    service.capture(request(service, "rebind", wiki_changes=[repair]))
    assert not service.status()["wiki"]["needs_review"]


def test_review_inventory_is_bounded_and_changed_sources_are_first(service, repo):
    base = accepted_rule(service)
    pages = [page(record_ref(base), page_id=f"info-{n:02d}") for n in range(32)]
    service.capture(request(service, "pages", wiki_changes=pages))
    (repo / "flow.md").write_text("Track the incoming batch id.\n")
    git(repo, "add", "flow.md")
    git(repo, "commit", "-qm", "Document retry")
    from cairn.code import source_digest
    from cairn.git import commit

    h = commit(repo)
    source = dict(
        base.sources[0].model_dump(),
        code_commit=h,
        path="flow.md",
        content_sha256=source_digest(repo, h, "flow.md"),
    )
    other = approve(service, service.capture(create(service, "other", sources=[source])))
    service.capture(
        request(
            service,
            "last",
            wiki_changes=[
                page(record_ref(service.read().view.records[other]), page_id="z-flow")
            ],
        )
    )
    assert not service.status()["wiki"]["needs_review"]
    (repo / "flow.md").write_text("Revised retry.\n")
    git(repo, "commit", "-qam", "Change only flow")
    status = service.status()["wiki"]
    assert status["total"] == 33 and status["truncated"] and len(status["items"]) == 32
    assert status["needs_review"] == 1 and status["items"][0]["page_id"] == "z-flow"
    assert status["items"][0]["review_reasons"] == ["SOURCE_OR_RECORD_CHANGED"]
    assert service.wiki_get(WikiGet(page_id="info-00"))["current"]
