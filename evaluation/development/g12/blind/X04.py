"""Whole-token protection, including exact multiplicity and ASCII-only folding."""

import asyncio
from datetime import UTC, datetime, timedelta, timezone

import pytest
from atlasrag.domain.errors import ProviderResponseError
from atlasrag.domain.requests import QueryFilters
from atlasrag.services.rag_core.query import QueryConstructionService, protected_terms
from stage8 import test_query_routing as fixtures


def _service(provider, attempts=3):
    return QueryConstructionService(
        provider=provider,
        max_attempts=attempts,
        clock=lambda: datetime(2026, 12, 31, 23, 30, tzinfo=UTC),
        timezone=timezone(timedelta(hours=8), name="Local"),
    )


def test_cjk_neighbors_trim_punctuation_without_splitting_filenames_or_versions():
    query = (
        "请查：--ＥＲＲ－１０...中文v2.0.7:、2.0.7。"
        "摘要A_1::B_c::Data3:，文档..guide-v2.0.PDF---"
        "还有Écache_key；Ｖ２．０．７和err-10"
    )
    assert protected_terms(query) == (
        "2.0.7",
        "a_1::b_c::data3",
        "cache_key",
        "err-10",
        "guide-v2.0.pdf",
        "v2.0.7",
    )
    assert protected_terms("查V1.2.pdf与1.2和V1.2") == ("1.2", "v1.2", "v1.2.pdf")
    assert protected_terms("x.md: y.DOCX... z.XLSX. a.TXT b.pdf") == (
        "a.txt",
        "b.pdf",
        "x.md",
        "y.docx",
        "z.xlsx",
    )


def test_disallowed_whole_runs_do_not_leak_valid_inner_terms_or_non_ascii_casefolds():
    for invalid in (
        "id:ERR-4",
        "ERR-4:Type",
        "aa-1--bb-2",
        "1.2.3alpha",
        "A::1bad::Good",
        "A:::B",
        "_X::ok",
        "data.xlsx.old",
        "ERR-10_notes",
        "v1..2",
        "X1.2",
        "ß-42",
        "İD-9",
        "ıd-5",
        "v٣.٥",
        "A-3",
        "3.4:5.6",
        "foo_bar:xx",
    ):
        assert protected_terms(invalid) == (), invalid
    long_invalid = "Api::" * 2048 + "9"
    assert protected_terms(long_invalid + "，OK-7") == ("ok-7",)


@pytest.mark.asyncio
async def test_original_and_rewritten_terms_are_bags_even_if_their_sets_agree():
    raw = "对比ERR-10、ＥＲＲ－１０ 与 v1.2 和 A_b::C_2"
    corrected = "   Ｖ１．２处理 A_B::C_2，ＥＲＲ－１０ 与 err-10   "
    provider = fixtures.FakeRewrite(
        "ERR-10 v1.2 v1.2 A_b::C_2",
        "ERR-10 ERR-10 ERR-10 v1.2 A_b::C_2",
        corrected,
    )
    filters = QueryFilters(file_name="guide.md")
    result = await asyncio.wait_for(
        _service(provider).construct(fixtures.request(raw, filters)), 5
    )
    assert result.attempts == 3 and not result.used_fallback
    assert result.request.retrieval_query == corrected.strip()
    assert result.request.original_query == raw and result.request.filters == filters
    assert provider.calls == [(raw, "2027-01-01T07:30:00+08:00", "Local")] * 3


@pytest.mark.asyncio
async def test_no_terms_also_forbids_invention_and_preserves_untrimmed_fallback():
    raw = "  项目说明是什么？  "
    filters = QueryFilters(sheet_name="Overview")
    provider = fixtures.FakeRewrite("见 ERR-77", "查 README.md", "项目介绍")
    result = await asyncio.wait_for(
        _service(provider, 2).construct(fixtures.request(raw, filters)), 5
    )
    assert result.attempts == len(provider.calls) == 2 and result.used_fallback
    assert result.request.retrieval_query == result.request.original_query == raw
    assert result.request.filters == filters


@pytest.mark.asyncio
async def test_missing_version_prefix_and_substring_mutation_consume_same_retry_budget():
    raw = "ERR-10 的 v1.2 与 1.2"
    provider = fixtures.FakeRewrite(
        ProviderResponseError(),
        "ERR-10 的 1.2 与 1.2",
        "ERR-100 的 v1.2 与 11.20",
    )
    outcome = await asyncio.wait_for(_service(provider).construct(fixtures.request(raw)), 5)
    assert outcome.used_fallback and outcome.attempts == len(provider.calls) == 3
    assert outcome.request.retrieval_query == raw
    cancelled = fixtures.FakeRewrite(asyncio.CancelledError("stop"), raw)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(_service(cancelled).construct(fixtures.request(raw)), 5)
    assert len(cancelled.calls) == 1


def _local(raw, rewritten, *, file="guide.xlsx"):
    from atlasrag.domain.enums import SourceType
    from atlasrag.domain.requests import LocalRetrievalRequest

    return LocalRetrievalRequest(
        original_query=raw,
        retrieval_query=rewritten,
        filters=QueryFilters(file_name=file, source_type=SourceType.XLSX, sheet_name="Costs"),
    )


def _route(base, current, status, *, attempt=1, budget=1):
    from atlasrag.services.rag_core.routing import CorrectiveRoutingService

    return CorrectiveRoutingService(max_retries=budget).decide(
        base=base,
        current=current,
        result=fixtures.result(status),
        attempt_index=attempt,
    )


def test_stale_base_identity_blocks_retry_even_if_proposed_rewrite_is_perfect():
    from atlasrag.domain.enums import LocalEvidenceStatus, LocalExecutionStatus
    from atlasrag.services.rag_core.routing import CorrectiveAction, CorrectiveRoutingService

    current = _local("查ERR-7、ERR-7 与 v1.2", "older draft")
    for original in ("ERR-7 v1.2", "ERR-7 ERR-7 1.2", "ERR-70 ERR-7 v1.2"):
        stale = _local(original, current.original_query)
        for status in (LocalEvidenceStatus.AMBIGUOUS, LocalEvidenceStatus.INSUFFICIENT):
            decision = _route(stale, current, status)
            assert decision.action is CorrectiveAction.WEB and decision.request is None
        assert (
            _route(stale, current, LocalEvidenceStatus.SUFFICIENT).action
            is CorrectiveAction.ANSWER
        )
        unavailable = fixtures.result(
            LocalEvidenceStatus.INSUFFICIENT, execution=LocalExecutionStatus.UNAVAILABLE
        )
        decision = CorrectiveRoutingService().decide(
            base=stale,
            current=current,
            result=unavailable,
            attempt_index=1,
        )
        assert decision.action is CorrectiveAction.WEB and decision.request is None


def test_repair_uses_current_raw_text_and_preserves_all_non_file_filters():
    from atlasrag.domain.enums import LocalEvidenceStatus
    from atlasrag.services.rag_core.routing import CorrectiveAction

    for raw, equivalent, broken in (
        ("  对比ＥＲＲ－７和 ERR-7 与 V1.2  ", "v1.2 err-7 err-7", "v1.2 err-7"),
        ("  普通问句  ", "换个说法", "新增terms.pdf"),
        ("检查A_b::C_2", "A_B::c_2", "A_b::C_20"),
    ):
        current, base = _local(raw, "old"), _local(equivalent, broken)
        decision = _route(base, current, LocalEvidenceStatus.INSUFFICIENT)
        assert decision.action is CorrectiveAction.RETRY_LOCAL
        assert decision.request == _local(raw, raw, file=None)
        assert current.filters.file_name == "guide.xlsx" and base.retrieval_query == broken
        assert (
            _route(base, current, LocalEvidenceStatus.INSUFFICIENT, attempt=2).action
            is CorrectiveAction.WEB
        )
        assert (
            _route(base, current, LocalEvidenceStatus.INSUFFICIENT, budget=0).action
            is CorrectiveAction.WEB
        )
        unscoped = _local(raw, "old", file=None)
        assert (
            _route(base, unscoped, LocalEvidenceStatus.INSUFFICIENT).action
            is CorrectiveAction.WEB
        )


def test_ambiguous_retry_checks_the_actual_candidate_not_an_unused_stale_rewrite():
    from atlasrag.domain.enums import LocalEvidenceStatus
    from atlasrag.services.rag_core.routing import CorrectiveAction

    raw = "版本v1.2"
    base = _local(raw, "v11.20")
    same = _local(raw, raw, file=None)
    ambiguous = LocalEvidenceStatus.AMBIGUOUS
    assert _route(base, same, ambiguous).action is CorrectiveAction.WEB
    retry = _route(base, _local(raw, "v11.20", file=None), ambiguous)
    assert retry.action is CorrectiveAction.RETRY_LOCAL and retry.request == same
    assert _route(base, _local(raw, raw), ambiguous).request == same
    valid = _local("对比Ｖ１．２", "成本 V1.2")
    kept = _route(valid, _local(raw, "v11.20"), LocalEvidenceStatus.INSUFFICIENT)
    assert kept.action is CorrectiveAction.RETRY_LOCAL
    assert kept.request == _local(raw, "成本 V1.2", file=None)


@pytest.mark.asyncio
async def test_real_corrective_graph_repairs_old_query_construction_result_once():
    from atlasrag.application.rag_core import RagCoreRunner
    from atlasrag.graphs.rag_core.subgraph import RagCoreServices
    from atlasrag.services.rag_core.boundary import AnswerInputBuilder
    from atlasrag.services.rag_core.completion import CompletionAssessor
    from atlasrag.services.rag_core.query import QueryConstructionResult
    from atlasrag.services.rag_core.routing import CorrectiveRoutingService
    from stage9 import test_observation_correlation as graph

    raw = "  处理ERR-10、ERR-10 与V2.0  "
    old = _local(raw, "处理 ERR-100 与 V2.0")
    seen = []

    class Legacy:
        async def construct(self, request):
            return QueryConstructionResult(request=old, attempts=1, used_fallback=False)

    class CaptureLocal(graph.Local):
        async def run(self, request):
            seen.append(request)
            return await super().run(request)

    runner = RagCoreRunner(
        RagCoreServices(
            query_construction=Legacy(),
            local_evidence=CaptureLocal(),
            routing=CorrectiveRoutingService(max_retries=1),
            web_evidence=graph.Web(),
            answer_input=AnswerInputBuilder(),
            answer=graph.Answer(),
            completion=CompletionAssessor(),
        )
    )
    output = await asyncio.wait_for(
        runner.run_with_facts(fixtures.request(raw, old.filters)), 10
    )
    assert seen == [old, _local(raw, raw, file=None)]
    assert not output.web_invoked and output.result.final_response.answer_text == "Answer."
