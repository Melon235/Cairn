"""Opt-in explicit target. Missing infrastructure fails this gate."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from cairn import atlas, atlas_worker
from cairn.binding import bind
from cairn.context import ContextRequest, QueryService, TaskScope
from cairn.errors import CairnError
from cairn.evidence import maintenance, publication, sync
from cairn.service import MemoryService

from .support import approve, create, modify


def test_expand_before_cap_with_actual_atlasrag_selector():
    root = Path(os.environ["CAIRN_ATLAS_ROOT"])
    assert atlas.commit(root) == atlas.ATLAS_COMMIT
    subprocess.run(
        [
            os.environ["CAIRN_ATLAS_PYTHON"],
            "-I",
            "-B",
            Path(__file__).with_name("atlas_selection_probe.py"),
            root,
            Path(atlas_worker.__file__).parent,
        ],
        env={
            "PATH": os.environ["PATH"],
            "HF_HUB_OFFLINE": "1",
            "CAIRN_ATLAS_DSN": "postgresql://test@127.0.0.1:5432/cairn_atlas_test",
            "CAIRN_MILVUS_URI": "http://127.0.0.1:19530",
        },
        check=True,
        timeout=90,
    )


def test_real_ingestion_hybrid_scope_and_maintenance(service, tmp_path, repo, monkeypatch):
    assert atlas.configured(), "Configure a dedicated AtlasRAG stack"
    other = MemoryService(bind(tmp_path / "second", tmp_path / "home", repo, "shop", "other"))
    foreign = approve(
        other,
        other.capture(
            create(other, "private", title="Foreign audit", body="foreign_only retry batch ID")
        ),
    )
    sync(other)
    dev = service
    mid = approve(dev, dev.capture(create(dev, "own", scope={"modules": ["billing"]})))
    blocked = approve(
        dev,
        dev.capture(create(dev, "tax", title="Separate module", scope={"modules": ["tax"]})),
    )
    dev.capture(create(dev, "pending", title="Unapproved proposal"))
    indexed = sync(dev)
    with dev.db.connection() as conn:
        pub = publication(dev.db, conn)
        assert {entry.memory_id for entry in pub.entries.values()} == {mid, blocked}
    assert indexed["documents"] == 2
    assert (
        indexed["pipeline"]
        == "91562c1705cc9f7cac47cf8447422afccc225bf2904aff3bb490d5c356c853f1"
    )
    assert dev.change_get("own").index_status == "READY"
    query = QueryService(dev)
    request = ContextRequest(
        task="foreign_only retry batch ID",
        phase="plan",
        scope=TaskScope(modules=("billing",)),
        token_budget=32000,
    )
    with maintenance(dev.db):
        structured = query.context(request)
        assert structured.degradation_reasons == ["ATLASRAG_MAINTENANCE"]
        assert structured.mandatory_constraints[0]["memory_id"] == mid
        assert not structured.supporting_documents

    pack = query.context(request)
    assert not pack.degradation_reasons
    assert pack.retrieval_mode == "STRUCTURED+HYBRID"
    assert (
        pack.committed_memory_revision
        == pack.projected_memory_revision
        == pack.indexed_memory_revision
    )
    assert foreign not in pack.model_dump_json() and blocked not in pack.model_dump_json()
    assert len(pack.supporting_documents) == 1
    doc = pack.supporting_documents[0]
    assert doc["memory_id"] == mid
    assert doc["record_version"] == pack.mandatory_constraints[0]["record_version"]
    assert doc["sources"] == pack.mandatory_constraints[0]["sources"]
    assert doc["document_id"].startswith("doc_") and doc["revision_id"].startswith("rev_")
    assert doc["retrieval_chunk_ids"] and doc["context_id"] not in doc["retrieval_chunk_ids"]
    assert doc["dense_hits"] == doc["bm25_hits"] == 1
    assert doc["ordering"] == "RERANKER"
    assert all(
        doc["scores"][key] is not None
        for key in ("dense_score", "bm25_score", "fusion_score", "rerank_score")
    )
    assert "Keep the batch ID" in doc["content"] and "foreign_only" not in doc["content"]

    old = dev.read().view.records[mid]
    approve(dev, dev.capture(modify(dev, old, "remove", op="deprecate_proposal")))
    revoked = query.context(request)
    assert revoked.degradation_reasons == ["INDEX_LAG"]
    assert not revoked.mandatory_constraints and not revoked.supporting_documents
    assert (
        revoked.indexed_memory_revision
        == indexed["indexed_memory_revision"]
        != revoked.memory_revision
    )
    after = query.context(
        request.model_copy(update={"scope": TaskScope(modules=("billing", "tax"))})
    )
    assert after.degradation_reasons == ["INDEX_LAG"] and after.supporting_documents
    assert {d["memory_id"] for d in after.supporting_documents} == {blocked}
    assert mid not in after.model_dump_json()
    # A real refusal on a loopback address never falls back to an Internet search.
    monkeypatch.setenv("CAIRN_MILVUS_URI", "http://127.0.0.1:1")
    with pytest.raises(CairnError, match="INDEX_UNAVAILABLE"):
        sync(dev)
    degraded = query.context(request.model_copy(update={"scope": TaskScope(modules=("tax",))}))
    assert "INDEX_UNAVAILABLE" in degraded.degradation_reasons
    assert degraded.retrieval_mode == "STRUCTURED" and not degraded.supporting_documents
    assert degraded.mandatory_constraints[0]["memory_id"] == blocked
    assert degraded.indexed_memory_revision == indexed["indexed_memory_revision"]


def test_restored_store_rebuilds_semantics(service, tmp_path, repo):
    from cairn.archives import Archives
    from cairn.context import MemoryQuery

    assert atlas.configured()
    rule = approve(
        service,
        service.capture(
            create(service, "original", body="Retain the original invoice number on retry.")
        ),
    )
    current = QueryService(service).query(MemoryQuery(mandatory_only=True))
    initial = sync(service)
    archives = Archives(service)
    job = archives.create("full")
    service.capture(create(service, "later", kind="LESSON", conditions=["later stage"]))
    root = tmp_path / "restored"
    report = archives.restore(job["archive_id"], root)
    assert report["semantic_index"] == "REBUILD_REQUIRED"
    recovered = MemoryService(bind(tmp_path / "recovery", root, repo, "shop", "dev"))
    assert recovered.status()["indexed_memory_revision"] is None
    assert QueryService(recovered).query(MemoryQuery(mandatory_only=True)) == current
    request = ContextRequest(
        task="original invoice number retry", phase="plan", token_budget=30000
    )
    before = QueryService(recovered).context(request)
    assert before.retrieval_mode == "STRUCTURED" and not before.supporting_documents
    rebuilt = sync(recovered)
    assert rebuilt["built_documents"] == 1 and rebuilt["reused_documents"] == 0
    assert rebuilt["indexed_memory_revision"] == initial["indexed_memory_revision"]
    assert rebuilt["generation"] != initial["generation"]
    pack = QueryService(recovered).context(request)
    assert pack.retrieval_mode == "STRUCTURED+HYBRID" and not pack.degradation_reasons
    assert pack.supporting_documents[0]["memory_id"] == rule
    assert "original invoice number" in pack.supporting_documents[0]["content"]
    assert not pack.lessons
    with recovered.db.connection() as conn:
        new = publication(recovered.db, conn)
        old = publication(service.db, conn)
        assert not set(new.entries).intersection(old.entries)
        assert (
            pack.supporting_documents[0]["document_id"]
            == next(iter(new.entries.values())).document.document_id
        )


def test_import_contract_cli_maps_three_parents_to_one_rule(service, tmp_path, repo):
    """Reproduce the Chinese runbook example, including conditions and exceptions."""
    assert atlas.configured()
    fixture = Path(__file__).parents[2] / "examples/import_demo/contract.md"
    (repo / "design.md").write_bytes(fixture.read_bytes())
    subprocess.run(["git", "commit", "-qam", "Import contract"], cwd=repo, check=True)
    _, body, condition, exception = fixture.read_text().strip().split("\n\n")
    scope = {"modules": ["imports"]}
    req = create(
        service,
        "imports",
        title="超时重试",
        body=body,
        scope=scope,
        conditions=[condition],
        exceptions=[exception],
    )
    mid = approve(service, service.capture(req))
    cli = [Path(sys.executable).with_name("cairn"), "--config", tmp_path / "cfg"]
    sync_info = json.loads(subprocess.check_output([*cli, "index", "sync"], timeout=960))
    assert sync_info["documents"] == 1
    request = dict(task="超时 batch_id 导入重试", phase="plan", scope=scope, token_budget=16000)
    pack = json.loads(
        subprocess.check_output(
            [*cli, "context", "-"], input=json.dumps(request).encode(), timeout=240
        )
    )
    assert pack["coverage"]["complete"] and not pack["degradation_reasons"]
    assert pack["memory_revision"] == sync_info["indexed_memory_revision"]
    (rule,) = pack["mandatory_constraints"]
    assert rule["memory_id"] == mid
    docs = pack["supporting_documents"]
    assert len(docs) == len({d["context_id"] for d in docs}) == 3
    assert len({(d["document_id"], d["revision_id"]) for d in docs}) == 1
    assert all(any(text in d["content"] for d in docs) for text in [body, condition, exception])
    # Branch totals describe a single retrieval. Don't sum them over parent blocks.
    assert {d["dense_hits"] for d in docs} == {3}
    assert len({d["bm25_hits"] for d in docs}) == 1 and docs[0]["bm25_hits"] > 0
    for parent in docs:
        assert parent["memory_id"] == mid and parent["record_version"] == rule["record_version"]
        assert parent["sources"] == rule["sources"]
        assert parent["retrieval_chunk_ids"] and parent["ordering"] == "RERANKER"
    rechecked = json.loads(subprocess.check_output([*cli, "index", "sync"], timeout=960))
    assert rechecked["generation"] == sync_info["generation"]
    assert rechecked["built_documents"] == 0 and rechecked["reused_documents"] == 1
    rebuilt = json.loads(
        subprocess.check_output([*cli, "index", "sync", "--full"], timeout=960)
    )
    assert rebuilt["generation"] != sync_info["generation"]
    assert rebuilt["built_documents"] == 1 and rebuilt["reused_documents"] == 0
