import pytest
from pydantic import ValidationError

from cairn.changes import ChangeRequest, ReceiptCore
from cairn.errors import CairnError
from cairn.pages import WikiChange, WikiGet, WikiState, page_path, parse_page
from cairn.safety import canonical, digest

COMMIT = "a" * 40
VERSION = "b" * 64
SNAPSHOT = {
    "head_commit": COMMIT,
    "dirty_patch_sha256": None,
    "untracked_manifest_sha256": None,
    "captured_at": "2026-12-14T00:00:00+00:00",
    "validation_state": "source_checked",
}
SECTIONS = [{"section_id": "identity", "title": "Identity", "body": "Reuse the batch ID."}]


def change(**overrides):
    return {
        "op": "create",
        "page_id": "retry",
        "title": "Retry protocol",
        "kind": "workflow",
        "scope": {"modules": ["ingestion"]},
        "sections": SECTIONS,
        "references": [{"memory_id": "rule", "record_version": VERSION, "source_ids": ["src"]}],
        **overrides,
    }


def capture(**overrides):
    return {
        "project_id": "shop",
        "workspace_id": "dev",
        "change_id": "change",
        "idempotency_key": "key",
        "expected_memory_revision": COMMIT,
        "code_snapshot": SNAPSHOT,
        "summary": "Update the retry explanation",
        **overrides,
    }


@pytest.mark.parametrize(
    "overrides",
    [
        {"op": "update"},
        {"expected_page_version": VERSION},
        {"page_id": "../policy"},
        {"kind": "business_rule"},
        {"publication_status": "PUBLISHED"},
        {"sections": []},
        {"sections": SECTIONS * 2},
        {"sections": [{**SECTIONS[0], "body": "规" * 22_000}]},
        {"references": []},
        {"references": [{"operation_index": True, "source_ids": ["src"]}]},
        {"references": [{"operation_index": -1, "source_ids": ["src"]}]},
        {"references": [{"operation_index": 0, "source_ids": ["src", "src"]}]},
        {"references": [{"operation_index": 0, "proposal_id": "prop", "source_ids": ["src"]}]},
        {"references": [{"memory_id": "rule", "source_ids": ["src"]}]},
        {"references": [{"proposal_id": "prop", "source_ids": []}]},
        {"references": [{"proposal_id": "prop", "source_ids": ["src"]}] * 2},
        {
            "references": [
                {"proposal_id": "prop-a", "source_ids": [f"src{i}" for i in range(32)]},
                {"proposal_id": "prop-b", "source_ids": ["other"]},
            ]
        },
    ],
)
def test_wiki_write_shape(overrides):
    with pytest.raises(ValidationError):
        WikiChange.model_validate(change(**overrides))


def test_wiki_closure_exclusivity_and_request_bounds():
    req = ChangeRequest.model_validate(capture(wiki_changes=[change()]))
    assert req.wiki_changes[0].page_id == "retry"
    for invalid in (
        capture(wiki_changes=[change()], noop_reason="No change"),
        capture(wiki_changes=[change(), change()]),
        capture(
            wiki_changes=[change(references=[{"operation_index": 0, "source_ids": ["src"]}])]
        ),
        capture(
            wiki_changes=[
                change(
                    page_id=f"page-{index}",
                    references=[
                        {"proposal_id": "prop", "source_ids": [f"src{i}" for i in range(32)]}
                    ],
                )
                for index in range(3)
            ]
        ),
    ):
        with pytest.raises(ValidationError):
            ChangeRequest.model_validate(invalid)


def test_old_request_and_receipt_keep_canonical_encoding():
    payload = capture(
        changed_paths=[], test_evidence=[], operations=[], noop_reason="Formatting only"
    )
    legacy_request = canonical(payload)
    request = ChangeRequest.model_validate_json(legacy_request)
    assert request.wiki_changes == ()
    assert canonical(request) == legacy_request
    assert digest(request) == digest(payload)
    assert (
        canonical(ChangeRequest.model_validate({**payload, "wiki_changes": []}))
        == legacy_request
    )

    data = {
        "receipt_id": "receipt",
        "project_id": request.project_id,
        "workspace_id": request.workspace_id,
        "change_id": request.change_id,
        "key_digest": digest(request.idempotency_key),
        "payload_hash": digest(payload),
        "code_snapshot": SNAPSHOT,
        "summary": request.summary,
        "changed_paths": [],
        "test_evidence": [],
        "test_validation": "client_reported",
        "noop_reason": request.noop_reason,
        "knowledge_effect": "NO_KNOWLEDGE_CHANGE",
        "durability": "COMMITTED",
        "accepted_ids": [],
        "proposal_ids": [],
        "trace_id": "trace",
        "created_at": "2026-12-14T00:00:00+00:00",
        "author": "agent",
    }
    legacy_receipt = canonical(data)
    receipt = ReceiptCore.model_validate_json(legacy_receipt)
    assert receipt.wiki_results == ()
    assert canonical(receipt) == legacy_receipt
    assert canonical(ReceiptCore.model_validate({**data, "wiki_results": []})) == legacy_receipt


def test_page_storage_validation():
    source = {
        "repo": "shop",
        "source_id": "src",
        "kind": "design_document",
        "code_commit": COMMIT,
        "path": "design.md",
        "content_sha256": VERSION,
    }
    reference = {"memory_id": "rule", "record_version": VERSION, "sources": [source]}
    published = {
        "project_id": "shop",
        "workspace_id": "dev",
        "page_id": "retry",
        "title": "Retry protocol",
        "kind": "workflow",
        "scope": {"modules": ["ingestion"]},
        "sections": SECTIONS,
        "references": [reference],
        "publication_status": "PUBLISHED",
        "change_id": "write",
        "author": "agent",
        "created_at": SNAPSHOT["captured_at"],
        "code_commit": COMMIT,
    }
    pending = {
        **published,
        "publication_status": "PENDING",
        "references": [{**reference, "proposal_id": "prop"}],
    }
    state = WikiState.model_validate({"latest": pending, "published": published})
    path = page_path("dev", "retry")
    encoded = canonical(state)
    assert parse_page(path, encoded, "shop") == state
    assert state.latest.page_version == digest(state.latest)
    assert state.published_page == state.published
    payload = state.model_dump(mode="json")
    stored_published, stored_pending = payload["published"], payload["latest"]
    stored_reference = stored_published["references"][0]
    for filename, content, project in (
        (page_path("other", "retry"), encoded, "shop"),
        (page_path("dev", "other"), encoded, "shop"),
        (path, encoded, "other"),
        (path, encoded + b"\n", "shop"),
        (path, canonical({"latest": stored_published, "published": stored_published}), "shop"),
        (
            path,
            canonical({"latest": {**stored_pending, "references": [stored_reference]}}),
            "shop",
        ),
        (
            path,
            canonical(
                {
                    "latest": {
                        **stored_published,
                        "references": [
                            {
                                **stored_reference,
                                "sources": [
                                    {**stored_reference["sources"][0], "repo": "other"}
                                ],
                            },
                        ],
                    }
                }
            ),
            "shop",
        ),
    ):
        with pytest.raises(CairnError, match="MEMORY_NOT_READY"):
            parse_page(filename, content, project)


def test_wiki_get_uses_bound_scope():
    assert WikiGet(page_id="retry").view == "published"
    with pytest.raises(ValidationError):
        WikiGet.model_validate({"page_id": "retry", "workspace_id": "alternate"})
