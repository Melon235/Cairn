"""Real PG publication with an explicitly synthetic wire adapter."""

import pytest

from cairn import atlas
from cairn.context import ContextRequest, QueryService
from cairn.errors import CairnError
from cairn.evidence import maintenance, sync
from cairn.safety import digest, sha
from cairn.service import MemoryService

from .support import approve, create, modify

TASK = ContextRequest(task="retry", phase="plan", token_budget=30000)


class Adapter:
    def __init__(self):
        self.history = []
        self.wrong = False
        self.stored = {}

    def invoke(self, data):
        self.history.append(data)
        if data["action"] == "build":
            documents = {name: self.stored[name] for name in data["reuse"]}
            for name, content_hash in data["manifest"].items():
                doc = "doc_" + digest({"relative_source_path": name})
                rev = "rev_" + digest(
                    {
                        "document_id": doc,
                        "content_hash": content_hash,
                        "pipeline_fingerprint": atlas.PIPELINE,
                    }
                )
                documents[name] = dict(
                    document_id=doc,
                    revision_id=rev,
                    parents={"parent": sha(b"parent text")},
                    hits={"hit": {"context_id": "parent", "sha256": sha(b"child")}},
                )
                self.stored[name] = documents[name]
            return dict(documents=documents, pipeline=atlas.PIPELINE)
        doc = next(iter(data["documents"].values()))
        return dict(
            mode="HYBRID",
            ordering="RERANKER",
            dense_hits=1,
            bm25_hits=1,
            evidence=[
                dict(
                    document_id=doc["document_id"],
                    revision_id=doc["revision_id"],
                    retrieval_chunk_ids=["hit"],
                    context_id="parent",
                    content="other" if self.wrong else "parent text",
                    scores={"rerank_score": 0.9},
                )
            ],
        )


@pytest.fixture
def adapter(monkeypatch):
    adapter = Adapter()
    monkeypatch.setattr(atlas, "configured", lambda: True)
    monkeypatch.setattr(atlas, "backend", lambda: "f" * 64)
    monkeypatch.setattr(atlas, "invoke", adapter.invoke)
    return adapter


def test_old_pipeline_watermark_requires_rebuild(service, adapter, monkeypatch):
    service.capture(create(service, "fact", kind="LESSON", conditions=["retry"]))
    sync(service)
    monkeypatch.setattr(atlas, "PIPELINE", "b" * 64)
    result = QueryService(service).context(TASK)
    assert (
        result.degradation_reasons == ["INDEX_UNAVAILABLE"] and not result.supporting_documents
    )
    assert service.change_get("fact").index_status == "PENDING"
    assert len(adapter.history) == 1


def test_integrity_maintenance_and_current_revision(service, adapter):
    receipt = service.capture(create(service, "fact", kind="LESSON", conditions=["retry"]))
    sync(service)
    query = QueryService(service)
    assert query.context(TASK).supporting_documents[0]["content"] == "parent text"
    adapter.wrong = True
    bad = query.context(TASK)
    assert not bad.supporting_documents and bad.degradation_reasons == ["INDEX_UNAVAILABLE"]
    with maintenance(service.db):
        assert query.context(TASK).degradation_reasons == ["ATLASRAG_MAINTENANCE"]
    assert len(adapter.history) == 3
    record = service.read().view.records[receipt.accepted_ids[0]]
    service.capture(
        modify(service, record, "update", body="Use the new revision", conditions=["retry"])
    )
    lag = query.context(TASK)
    assert not lag.supporting_documents and lag.lessons[0]["body"] == "Use the new revision"
    assert lag.degradation_reasons == ["INDEX_LAG"] and len(adapter.history) == 3


def test_interrupted_index_cannot_replace_last_mapping(service, adapter):
    service.capture(create(service, "fact", kind="LESSON", conditions=["retry"]))
    first = sync(service)
    service.capture(create(service, "more", kind="LESSON", conditions=["retry"]))

    def crash(point):
        if point == "before_index_publish":
            raise RuntimeError

    with pytest.raises(RuntimeError):
        sync(MemoryService(service.bound, fault=crash))
    old = QueryService(service).context(TASK)
    assert len(old.lessons) == 2 and len(old.supporting_documents) == 1
    assert old.indexed_memory_revision == first["indexed_memory_revision"]
    assert old.degradation_reasons == ["INDEX_LAG"]
    assert len(adapter.history[-1]["documents"]) == 1


def test_export_manifest_rechecked_before_index(service, adapter):
    service.capture(create(service, "fact", kind="LESSON", conditions=["retry"]))

    def change(point):
        if point == "after_export":
            next((service.store.directory / "exports").glob("*/documents/*.md")).write_text(
                "changed"
            )

    with pytest.raises(CairnError, match="INDEX_UNAVAILABLE"):
        sync(MemoryService(service.bound, fault=change))
    assert not adapter.history and service.status()["indexed_memory_revision"] is None


def test_active_view_changes_during_semantic_call(service, adapter, monkeypatch):
    service.capture(create(service, "fact", kind="LESSON", conditions=["retry"]))
    sync(service)

    def write(data):
        service.capture(create(service, "more", kind="LESSON", conditions=["new"]))
        return adapter.invoke(data)

    monkeypatch.setattr(atlas, "invoke", write)
    with pytest.raises(CairnError, match="REVISION_CONFLICT"):
        QueryService(service).context(TASK)


def test_corrupt_publication_cannot_feed_a_query(service, adapter):
    service.capture(create(service, "fact", kind="LESSON", conditions=["retry"]))
    sync(service)
    with service.db.connection() as conn:
        conn.execute(
            "UPDATE cairn_v1.evidence SET mapping_hash='corrupt' WHERE store_id=%s",
            (service.db.store_id,),
        )
    result = QueryService(service).context(TASK)
    assert result.degradation_reasons == ["INDEX_UNAVAILABLE"] and result.lessons
    assert len(adapter.history) == 1


@pytest.mark.parametrize("change", ["revoke", "edit"])
def test_failed_worker_cannot_certify_stale_rule(service, adapter, monkeypatch, change):
    mid = approve(service, service.capture(create(service, "rule")))
    sync(service)
    old = service.read().view.records[mid]

    def fail(data):
        if change == "revoke":
            approve(
                service,
                service.capture(modify(service, old, "retire", op="deprecate_proposal")),
            )
        else:
            (service.bound.repo / "design.md").write_text("Edited while waiting")
        raise CairnError("INDEX_UNAVAILABLE")

    monkeypatch.setattr(atlas, "invoke", fail)
    expected = "REVISION_CONFLICT" if change == "revoke" else "VERSION_UNRESOLVED"
    with pytest.raises(CairnError, match=expected):
        QueryService(service).context(TASK)


def test_excerpt_never_loses_lesson_conditions_and_exceptions(service, adapter):
    service.capture(
        create(
            service,
            "big",
            kind="LESSON",
            conditions=["x" * 7000],
            exceptions=["Never for personal data"],
        )
    )
    sync(service)
    query = QueryService(service)
    small = query.context(TASK.model_copy(update={"token_budget": 6000}))
    assert not small.lessons and not small.supporting_documents
    assert small.coverage.omitted == 2 and not small.coverage.complete
    full = query.context(TASK)
    assert full.lessons[0]["exceptions"] == ["Never for personal data"]
    assert full.lessons[0]["record_version"] == full.supporting_documents[0]["record_version"]
