"""Same-runner overlap. Build real graphs, inject dependencies from the historical test module."""

import asyncio
from typing import Any, cast

import pytest


@pytest.mark.asyncio
async def test_same_runner_distinct_provenance():
    from atlasrag.application.hashing import request_hash
    from atlasrag.application.rag_core import RagCoreRunner
    from atlasrag.application.retrieval import RetrievalRunner
    from atlasrag.domain.enums import LocalEvidenceStatus, WebExecutionStatus
    from atlasrag.domain.requests import UserTurnRequest
    from atlasrag.domain.web import WebEvidenceResult
    from atlasrag.graphs.rag_core.subgraph import RagCoreServices
    from atlasrag.graphs.retrieval.graph import RetrievalGraphServices
    from atlasrag.services.rag_core.boundary import AnswerInputBuilder
    from atlasrag.services.rag_core.completion import CompletionAssessor
    from atlasrag.services.rag_core.routing import CorrectiveRoutingService
    from stage8.test_cache_provenance import (
        FakeAnswer,
        FakeQuery,
        local_result,
        make_services,
        web_evidence,
    )

    class SplitLocal:
        async def run(self, req):
            await asyncio.sleep(0)
            status = (
                LocalEvidenceStatus.SUFFICIENT
                if req.original_query == "alpha"
                else LocalEvidenceStatus.INSUFFICIENT
            )
            return local_result(status)

    _, web, redis, cache = make_services(
        local_result(LocalEvidenceStatus.SUFFICIENT),
        WebEvidenceResult(execution_status=WebExecutionStatus.OK, evidence=(web_evidence(),)),
    )
    core = RagCoreRunner(
        RagCoreServices(
            query_construction=cast(Any, FakeQuery()),
            local_evidence=cast(Any, SplitLocal()),
            routing=CorrectiveRoutingService(max_retries=1),
            web_evidence=cast(Any, web),
            answer_input=AnswerInputBuilder(),
            answer=cast(Any, FakeAnswer()),
            completion=CompletionAssessor(),
        )
    )
    runner = RetrievalRunner(RetrievalGraphServices(cache=cache, rag_core=core))
    local = UserTurnRequest(session_id="s1", query="alpha")
    external = UserTurnRequest(session_id="s1", query="beta")
    one, two = await asyncio.gather(runner.run(local), runner.run(external))
    assert one.citations and two.citations
    assert web.calls == 1 and redis.puts == 1
    assert set(redis.values) == {("s1", "runtime-a", request_hash(local))}
