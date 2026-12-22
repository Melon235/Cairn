"""Explicit paid gate. Two scoped synthetic queries, at most four HTTP attempts."""

import asyncio
import json
import os
from pathlib import Path

from mcp import Client

from cairn import atlas
from cairn.evidence import sync
from cairn.git import git
from cairn.rerank import Grant
from cairn.safety import canonical

from .support import approve, create, request
from .test_mcp import invoke, server
from .test_pages import accepted_rule, page, record_ref
from .test_wiki_evidence import QUERY


def test_scoped_authorized_reranking_with_reused_worker(service, repo, tmp_path):
    assert atlas.configured()
    Grant.load(Path(os.environ["CAIRN_RERANK_ENV"]), "shop/dev")
    (repo / "design.md").write_text(
        "Keep the batch ID on retry. Each attempt is separate. Cancelled batches cannot retry.\n"
    )
    git(repo, "commit", "-qam", "Synthetic retry sources")
    rule = accepted_rule(service)
    second = approve(
        service,
        service.capture(
            create(
                service, "cancel", title="Cancellation", body="Cancelled batches cannot retry."
            )
        ),
    )
    change = page(record_ref(rule), body=rule.body)
    service.capture(request(service, "guide", wiki_changes=[change]))
    built = sync(service)
    assert built["documents"] == 4
    params = server(tmp_path / "cfg")
    params.env.update(
        {
            k: os.environ[k]
            for k in (*atlas.VARIABLES, "CAIRN_RERANK_ENV", "HF_HOME", "CUDA_VISIBLE_DEVICES")
            if k in os.environ
        },
        CAIRN_ATLAS_TIMINGS="1",
    )

    async def run():
        async with Client(params, read_timeout_seconds=220) as client:
            broad = QUERY.model_dump(mode="json")
            narrow = dict(
                broad, scope={"modules": ["billing"]}, task="Can a cancelled batch retry?"
            )
            traces = []
            for i, payload in enumerate((broad, narrow)):
                pack = await invoke(client, "context_get", payload)
                assert pack["coverage"]["complete"] and not pack["degradation_reasons"]
                assert pack["retrieval_timings"]["reused_worker"] == bool(i)
                assert pack["budget"]["used"] == len(canonical(pack))
                trace = pack["rerank_trace"]
                traces.append(trace)
                assert trace["actual"] == "LLM" and trace["model"] == "deepseek-flash"
                assert trace["prompt_tokens"] and trace["completion_tokens"]
                assert 1 <= trace["attempts"] <= 2
                assert trace["covered"] == trace["pool_size"] == 3 - i
                assert pack["coverage"].get("wiki_deduplicated", 0) == 1 - i
                assert {r["memory_id"] for r in pack["mandatory_constraints"]} == {
                    rule.memory_id,
                    second,
                }
                assert [s["section_id"] for s in pack["wiki_context"]] == (
                    [] if i else ["attempt"]
                )
                docs = pack["supporting_documents"]
                assert len(docs) == 3 - i
                assert all(d["ordering"] == "RERANKER" for d in docs)
                assert {d["memory_id"] for d in docs if d["document_kind"] == "memory"} == {
                    rule.memory_id,
                    second,
                }
                print(
                    json.dumps(
                        dict(
                            trace_id=pack["trace_id"],
                            trace=trace,
                            timing=pack["retrieval_timings"],
                            parents=len(docs),
                            sections=len(pack["wiki_context"]),
                            deduplicated=pack["coverage"].get("wiki_deduplicated", 0),
                        )
                    ),
                    flush=True,
                )
            assert traces[0]["candidate_digest"] != traces[1]["candidate_digest"]
            # Same MCP process, but no document is eligible once the source has changed.
            (repo / "design.md").write_text("Recheck the retry requirements.\n")
            git(repo, "commit", "-qam", "Refresh source")
            stale = await invoke(client, "context_get", broad)
            assert stale["degradation_reasons"] == ["INDEX_LAG"]
            assert not stale.get("rerank_trace") and not stale["supporting_documents"]
            assert not stale["wiki_context"] and len(stale["mandatory_constraints"]) == 2
            assert all(
                r["source_status"] == "NEEDS_REVIEW" for r in stale["mandatory_constraints"]
            )
            print(
                json.dumps(
                    dict(
                        stale=stale["degradation_reasons"],
                        ranked=False,
                        rules=len(stale["mandatory_constraints"]),
                    )
                )
            )

    asyncio.run(run())
