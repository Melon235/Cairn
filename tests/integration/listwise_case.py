"""Explicit GPU/PG/Milvus gate. The paid case also needs a dedicated operator grant."""

import asyncio
import json
import os
from contextlib import closing
from pathlib import Path

from mcp import Client

from cairn import atlas, rerank
from cairn.atlas_session import WorkerSession
from cairn.context import ContextRequest, QueryService
from cairn.evidence import AtlasEvidence, sync
from cairn.rerank import Grant
from cairn.safety import digest
from tests.unit.test_rerank import configure

from .support import approve, create
from .test_mcp import invoke, server

TASK = ContextRequest(task="retry an invoice after timeout", phase="plan", token_budget=32000)


def prepare(service):
    assert atlas.configured()
    records = {}
    for key, title, body in (
        ("retry", "Invoice retry", "Reuse the invoice id after a timeout on retry."),
        ("color", "Project color", "The banner is sky blue."),
        ("refund", "Refunds", "Partial refunds retain a separate ticket."),
    ):
        mid = approve(service, service.capture(create(service, key, title=title, body=body)))
        records[mid] = service.read().view.records[mid]
    service.capture(create(service, "pending", title="Unapproved change"))
    built = sync(service)
    assert built["documents"] == 3 and built["pipeline"] == atlas.PIPELINE
    return records


def verify(documents, records, order):
    assert len(documents) == 3 and {d["memory_id"] for d in documents} == set(records)
    for doc in documents:
        record = records[doc["memory_id"]]
        assert doc["record_version"] == record.record_version
        assert doc["sources"] == [s.model_dump(mode="json") for s in record.sources]
        assert record.body in doc["content"] and doc["ordering"] == order
        assert doc["scores"]["fusion_score"] is not None
        assert doc["scores"]["rerank_score"] is None
        assert (
            doc["retrieval_chunk_ids"] and doc["context_id"] not in doc["retrieval_chunk_ids"]
        )


def test_denied_rerank_returns_verified_rrf(service, tmp_path, monkeypatch):
    records = prepare(service)
    monkeypatch.setenv("CAIRN_ATLAS_TIMINGS", "1")
    with closing(WorkerSession()) as session:
        reader = QueryService(service, AtlasEvidence(service.db, session))
        check_policy_refresh(reader, records, tmp_path, monkeypatch)


def check_policy_refresh(reader, records, tmp_path, monkeypatch):
    monkeypatch.setenv("CAIRN_RERANK_ENV", str(tmp_path / "missing"))
    pack = reader.context(TASK)
    assert not pack.retrieval_timings.reused_worker
    assert pack.degradation_reasons == ["RERANKER_DEGRADED"]
    assert pack.rerank_trace.actual == "RRF" and pack.rerank_trace.reason == "POLICY"
    assert pack.rerank_trace.attempts == 0
    verify(pack.supporting_documents, records, "RRF")
    scores = [d["scores"]["fusion_score"] for d in pack.supporting_documents]
    assert scores == sorted(scores, reverse=True)
    print(json.dumps(pack.rerank_trace.model_dump()))

    # Same real generation and provider, only the network transport is a double.
    policy = tmp_path / "bounded.env"
    configure(policy)
    monkeypatch.setenv("CAIRN_RERANK_ENV", str(policy))
    replies = iter([("TIMEOUT", b""), ("OK", b"not-json")])
    monkeypatch.setattr(rerank, "_post", lambda *_: next(replies))
    failed = reader.context(TASK)
    assert failed.retrieval_timings.reused_worker
    trace = failed.rerank_trace
    assert trace.reason == "INVALID_OUTPUT" and trace.actual == "RRF"
    assert trace.attempts == trace.missing_usage == 2
    assert failed.degradation_reasons == ["RERANKER_DEGRADED"]
    verify(failed.supporting_documents, records, "RRF")
    assert [d["memory_id"] for d in failed.supporting_documents] == [
        d["memory_id"] for d in pack.supporting_documents
    ]
    print(json.dumps({"mock_http": trace.model_dump()}))

    # Keep the same configuration path and interpreter. Revoke between calls.
    configure(policy, ALLOW_REMOTE="0")
    revoked = reader.context(TASK)
    assert revoked.retrieval_timings.reused_worker
    assert revoked.rerank_trace.actual == "RRF" and revoked.rerank_trace.reason == "POLICY"
    assert revoked.rerank_trace.attempts == 0
    assert revoked.degradation_reasons == ["RERANKER_DEGRADED"]
    verify(revoked.supporting_documents, records, "RRF")
    print(json.dumps({"revoked": revoked.rerank_trace.model_dump()}))


def test_authorized_real_listwise_over_stdio(service, tmp_path):
    Grant.load(Path(os.environ["CAIRN_RERANK_ENV"]), "shop/dev")
    records = prepare(service)
    params = server(tmp_path / "cfg")
    params.env.update(
        {
            k: os.environ[k]
            for k in (*atlas.VARIABLES, "CAIRN_RERANK_ENV", "HF_HOME", "CUDA_VISIBLE_DEVICES")
            if k in os.environ
        }
    )

    async def read():
        async with Client(params, read_timeout_seconds=210) as client:
            return await invoke(client, "context_get", TASK.model_dump(mode="json"))

    pack = asyncio.run(read())
    trace = pack.get("rerank_trace")
    print(
        json.dumps(
            dict(
                trace=trace,
                trace_id=pack["trace_id"],
                reasons=pack["degradation_reasons"],
                sources_digest=digest([doc["sources"] for doc in pack["supporting_documents"]]),
            )
        )
    )
    assert not pack["degradation_reasons"] and pack["coverage"]["complete"]
    assert trace["actual"] == "LLM" and trace["model"] == "deepseek-flash"
    assert trace["covered"] == trace["pool_size"] == 3 and 1 <= trace["attempts"] <= 2
    assert trace["prompt_tokens"] > 0 and trace["completion_tokens"] > 0
    assert pack["runtime_fingerprint"] == trace["runtime_fingerprint"]
    assert pack["indexed_memory_revision"] == pack["memory_revision"]
    verify(pack["supporting_documents"], records, "RERANKER")
