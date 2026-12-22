"""Use the real graph so observation attempts cross task and runner boundaries."""

import asyncio
import warnings

import pytest
from atlasrag.application.rag_core import RagCoreRunner
from atlasrag.domain import observation as obs
from atlasrag.domain.enums import LocalEvidenceStatus, LocalExecutionStatus
from atlasrag.domain.evidence import LocalEvidenceResult
from atlasrag.domain.requests import QueryFilters, UserTurnRequest
from atlasrag.graphs.rag_core.subgraph import RagCoreServices
from atlasrag.services.rag_core.boundary import AnswerInputBuilder
from atlasrag.services.rag_core.completion import CompletionAssessor
from atlasrag.services.rag_core.routing import CorrectiveRoutingService
from stage7 import helpers as evidence
from stage9 import test_observation_correlation as fixtures


def _context():
    return obs.current_invocation_id(), obs.current_attempt_index()


def _request(query):
    return UserTurnRequest(session_id="s", query=query, filters=QueryFilters(file_name="x.md"))


def _runner(local, capture, starts):
    class Query(fixtures.Query):
        async def construct(self, request):
            starts.append((request.query, *_context()))
            return await super().construct(request)

    return RagCoreRunner(
        RagCoreServices(
            query_construction=Query(),
            local_evidence=local,
            routing=CorrectiveRoutingService(max_retries=1),
            web_evidence=fixtures.Web(),
            answer_input=AnswerInputBuilder(),
            answer=fixtures.Answer(),
            completion=CompletionAssessor(),
            observer=capture,
        )
    )


def _success():
    return LocalEvidenceResult(
        execution_status=LocalExecutionStatus.OK,
        evidence_status=LocalEvidenceStatus.SUFFICIENT,
        selected_evidence=(evidence.local_evidence(),),
    )


def test_explicit_invocation_resets_even_the_same_name_and_unwinds_base_exceptions():
    before = _context()
    with obs.observation_invocation("same"), obs.observation_attempt(11):
        for error in (LookupError, asyncio.CancelledError):
            with pytest.raises(error):
                with obs.observation_invocation("same"):
                    assert _context() == ("same", 1)
                    with obs.observation_attempt(2):
                        with obs.observation_invocation("other"):
                            assert _context() == ("other", 1)
                        assert _context() == ("same", 2)
                        raise error("stop")
            assert _context() == ("same", 11)
    assert _context() == before


@pytest.mark.asyncio
async def test_reentry_on_attempt_two_across_both_apis_and_concurrent_child_tasks():
    starts, local_contexts = [], []
    capture = fixtures.Capture()

    class Reenter:
        async def run(self, request):
            name = request.original_query
            local_contexts.append((name, *_context()))
            if name != "outer":
                return _success()
            if request.filters.file_name:
                return await fixtures.AlwaysInsufficient().run(request)
            parent = _context()
            nested = await other.run(_request("direct"))
            assert nested.final_response.answer_text == "Answer."
            assert _context() == parent
            async with asyncio.TaskGroup() as group:
                one = group.create_task(runner.run(_request("same-instance")))
                two = group.create_task(other.run_with_facts(_request("other-instance")))
            assert one.result() == two.result().result
            assert two.result().web_invoked is False
            assert _context() == parent
            return _success()

    runner = _runner(Reenter(), capture, starts)
    other = _runner(Reenter(), capture, starts)
    before = _context()
    async with asyncio.timeout(15):
        with obs.observation_invocation("client"), obs.observation_attempt(9):
            answer = await runner.run_with_facts(_request("outer"))
            assert answer.web_invoked is False
            assert _context() == ("client", 9)
            assert await other.run(_request("sibling")) == answer.result
            assert _context() == ("client", 9)
    assert _context() == before
    assert len(starts) == 5 and all(index == 1 for _, _, index in starts)
    ids = {query: ident for query, ident, _ in starts}
    assert ids["sibling"] == ids["outer"] == "client"
    assert len(set(ids.values())) == 4 and all(ids.values())
    assert [(ident, n) for q, ident, n in local_contexts if q == "outer"] == [
        ("client", 1),
        ("client", 2),
    ]
    assert all((ident, n) == (ids[q], 1) for q, ident, n in local_contexts if q != "outer")
    assert {event.invocation_id for event in capture.events} == set(ids.values())
    answers = [event for event in capture.events if event.stage is obs.ObservationStage.ANSWER]
    assert [e.attempt_index for e in answers if e.invocation_id == "client"] == [2, 1]
    assert all(e.attempt_index == 1 for e in answers if e.invocation_id != "client")


@pytest.mark.asyncio
async def test_failed_runner_restores_external_attempt_then_unscoped_calls_get_fresh_ids():
    capture, starts = fixtures.Capture(), []

    class FailFirst:
        async def run(self, request):
            if request.original_query == "fail":
                raise LookupError("failed local read")
            return await fixtures.AlwaysInsufficient().run(request)

    runner = _runner(FailFirst(), capture, starts)
    before = _context()
    async with asyncio.timeout(15):
        with obs.observation_invocation("caller"), obs.observation_attempt(8):
            with pytest.raises(LookupError, match="failed local read"):
                await runner.run(_request("fail"))
            assert _context() == ("caller", 8)
            fact = await runner.run_with_facts(_request("after"))
            assert fact.web_invoked is True
            assert _context() == ("caller", 8)
        with obs.observation_attempt(5):
            first = await runner.run(_request("one"))
            assert _context() == (None, 5)
            second = await runner.run_with_facts(_request("two"))
            assert _context() == (None, 5)
    assert first == second.result and second.web_invoked is True
    assert _context() == before
    assert starts[:2] == [("fail", "caller", 1), ("after", "caller", 1)]
    assert all(ident and n == 1 for _, ident, n in starts)
    assert len({ident for _, ident, _ in starts}) == 3
    terminal = [e for e in capture.events if e.stage is obs.ObservationStage.ANSWER]
    assert len(terminal) == 3 and all(e.attempt_index == 2 for e in terminal)


@pytest.mark.asyncio
async def test_ordinary_observer_errors_are_redacted_even_under_warning_as_error():
    class Broken:
        def observe(self, event):
            raise ValueError("unpublished details")

    class Cancel:
        def observe(self, event):
            raise asyncio.CancelledError("observer cancelled")

    event = obs.ProductionObservation(stage=obs.ObservationStage.ANSWER, status="done")
    with pytest.warns(RuntimeWarning) as report:
        obs.deliver_observation(Broken(), event)
    assert len(report) == 1
    assert str(report[0].message) == "production observation delivery failed"
    async with asyncio.timeout(15):
        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            runner = _runner(fixtures.Local(), Broken(), [])
            result = await runner.run_with_facts(_request("work"))
            assert result.result.final_response.answer_text == "Answer."
            assert result.web_invoked is False
            with pytest.raises(asyncio.CancelledError, match="observer cancelled"):
                obs.deliver_observation(Cancel(), event)
