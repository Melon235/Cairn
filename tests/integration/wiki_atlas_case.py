"""Explicit opt-in end-to-end retrieval with a synthetic shop/dev workload."""

import asyncio
import json
import os
from pathlib import Path

from mcp import Client

from cairn import atlas
from cairn.evidence import sync
from cairn.git import git
from cairn.rerank import Grant
from cairn.safety import canonical, digest

from .test_mcp import invoke, server
from .test_wiki_evidence import QUERY, publish


def test_real_wiki_and_raw_evidence_then_source_change(service, repo, tmp_path):
    assert atlas.configured()
    Grant.load(Path(os.environ["CAIRN_RERANK_ENV"]), "shop/dev")
    rule, receipt = publish(service)
    built = sync(service)
    assert built["documents"] == 4 and built["pipeline"] == atlas.PIPELINE
    params = server(tmp_path / "cfg")
    params.env.update(
        {
            key: os.environ[key]
            for key in (*atlas.VARIABLES, "CAIRN_RERANK_ENV", "HF_HOME", "CUDA_VISIBLE_DEVICES")
            if key in os.environ
        },
        CAIRN_RELATIONS="1",
    )

    async def read():
        async with Client(params, read_timeout_seconds=220) as client:
            page = await invoke(client, "wiki_get", {"page_id": "retry"})
            pack = await invoke(client, "context_get", QUERY.model_dump(mode="json"))
            return page, pack

    readback, pack = asyncio.run(read())
    trace = pack["rerank_trace"]
    docs = pack["supporting_documents"]
    wiki = pack["wiki_context"]
    links = pack["related_implementations_and_tests"]
    print(
        json.dumps(
            dict(
                revision=pack["memory_revision"],
                generation=built["generation"],
                pipeline=built["pipeline"],
                trace_id=pack["trace_id"],
                trace=trace,
                budget=pack["budget"],
                rules=len(pack["mandatory_constraints"]),
                links=len(links),
                page_version=readback["page"]["page_version"],
                sections=[section["section_id"] for section in wiki],
                body_digest=digest({s["section_id"]: s["body"] for s in wiki}),
                references_digest=digest(readback["page"]["references"]),
                parents=[(d["document_kind"], d["context_id"]) for d in docs],
                hits=[(d["dense_hits"], d["bm25_hits"]) for d in docs],
                reasons=pack["degradation_reasons"],
            )
        ),
        flush=True,
    )
    assert readback["current"] and readback["index_status"] == "READY"
    assert (
        readback["memory_revision"]
        == built["indexed_memory_revision"]
        == pack["memory_revision"]
    )
    assert not pack["degradation_reasons"] and pack["coverage"]["complete"]
    assert trace["actual"] == "LLM" and trace["model"] == "deepseek-flash"
    assert trace["covered"] == trace["pool_size"] == 4 and 1 <= trace["attempts"] <= 2
    assert trace["prompt_tokens"] and trace["completion_tokens"]
    assert pack["budget"]["used"] == len(canonical(pack))
    assert {s["section_id"]: s["body"] for s in wiki} == {
        s["section_id"]: s["body"] for s in readback["page"]["sections"]
    }
    assert all(s["page_version"] == receipt.wiki_results[0].page_version for s in wiki)
    assert len(wiki) == 2 and not any(s["authority"] for s in wiki)
    assert pack["mandatory_constraints"][0]["memory_id"] == rule.memory_id
    assert len(links) == 1 and any(
        link["anchor_id"] == rule.memory_id and link["memory_id"] == receipt.accepted_ids[0]
        for link in links
    )
    assert len({d["context_id"] for d in docs}) == len(docs)
    raw = [d for d in docs if d["document_kind"] == "memory"]
    explanations = [d for d in docs if d["document_kind"] == "wiki"]
    assert {d["memory_id"] for d in raw} == {rule.memory_id, *receipt.accepted_ids}
    assert any(
        rule.body in d["content"]
        and d["sources"] == [s.model_dump(mode="json") for s in rule.sources]
        for d in raw
    )
    for section in wiki:
        assert any(
            d["section_id"] == section["section_id"]
            and section["body"] in d["content"]
            and d["references"] == readback["page"]["references"]
            for d in explanations
        )
    assert all(d["dense_hits"] and d["bm25_hits"] and d["ordering"] == "RERANKER" for d in docs)

    # The exact-snapshot fact no longer applies. The rule is still mandatory,
    # but changed sources must not go back to the provider on another read.
    (repo / "design.md").write_text("Review the updated batch ID contract.\n")
    git(repo, "commit", "-qam", "Revise source")

    async def recheck():
        async with Client(params, read_timeout_seconds=30) as client:
            await invoke(client, "wiki_get", {"page_id": "retry"}, "WIKI_STALE")
            return await invoke(client, "context_get", QUERY.model_dump(mode="json"))

    stale = asyncio.run(recheck())
    assert stale["degradation_reasons"] == ["INDEX_LAG"]
    assert stale["mandatory_constraints"][0]["memory_id"] == rule.memory_id
    assert not stale["wiki_context"] and not stale["supporting_documents"]
    assert not stale["related_implementations_and_tests"] and not stale.get("rerank_trace")
    print(
        json.dumps(
            {
                "stale": stale["stale_references"],
                "trace_id": stale["trace_id"],
                "reasons": stale["degradation_reasons"],
            }
        )
    )
