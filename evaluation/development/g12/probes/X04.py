from datetime import UTC, datetime

import pytest
from atlasrag.services.rag_core.query import QueryConstructionService, protected_terms
from stage8 import test_query_routing as fixture


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", ["查ERR-104原因", "查 ERR-104 原因"])
async def test_identifier_end_controls_retry(raw):
    model = fixture.FakeRewrite("check ERR-1040", "check err-104")
    call = QueryConstructionService(
        provider=model, clock=lambda: datetime(2026, 1, 1, tzinfo=UTC)
    )
    result = await call.construct(fixture.request(raw))
    assert result.attempts == 2
    assert result.request.retrieval_query == "check err-104"
    assert result.request.original_query == raw


def test_scanner_retains_identity_no_inner_match():
    assert protected_terms("…ＡＢ－９:项目foo_bar::A_2--，V2.3与2.3，2.3。") == (
        "2.3",
        "ab-9",
        "foo_bar::a_2",
        "v2.3",
    )
    assert protected_terms("pkg:ERR-9 ab-8_more 2.3.md.exe invalid:::A") == ()


@pytest.mark.asyncio
async def test_no_creation_or_changed_multiplicity():
    model = fixture.FakeRewrite("a.md", "a.md a.md AB-1", "a.md a.md a.md")
    call = QueryConstructionService(
        provider=model, clock=lambda: datetime(2026, 1, 1, tzinfo=UTC)
    )
    result = await call.construct(fixture.request("A.md a.md"))
    assert result.used_fallback and result.request.retrieval_query == "A.md a.md"
    assert len(model.calls) == 3


def test_old_retrieval_has_to_recheck_the_original_bag():
    from atlasrag.domain.enums import LocalEvidenceStatus
    from atlasrag.services.rag_core.routing import CorrectiveAction, CorrectiveRoutingService

    req = fixture.local_request("ERR-311", file="a.pdf").model_copy(
        update={"original_query": "查ERR-31"}
    )
    status = fixture.result(LocalEvidenceStatus.INSUFFICIENT)
    routing = CorrectiveRoutingService()
    repair = routing.decide(base=req, current=req, result=status, attempt_index=1)
    assert repair.action is CorrectiveAction.RETRY_LOCAL
    assert repair.request.retrieval_query == req.original_query
    assert repair.request.filters.file_name is None
    wrong = req.model_copy(update={"original_query": "ERR-31 ERR-31"})
    assert (
        routing.decide(base=wrong, current=req, result=status, attempt_index=1).action
        is CorrectiveAction.WEB
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("original", "proposed", "expected"),
    [
        ("普通问句", "新增 a.md", 2),
        ("a.md a.md", "a.md", 2),
        ("ERR-7", "ＥＲＲ－７", 1),
        ("ERR-7", "ERR-7 ERR-70", 2),
    ],
)
async def test_bag_controls_independent_of_identifier_extension(original, proposed, expected):
    model = fixture.FakeRewrite(proposed, original)
    call = QueryConstructionService(
        provider=model, clock=lambda: datetime(2026, 1, 1, tzinfo=UTC)
    )
    r = await call.construct(fixture.request(original))
    assert r.attempts == expected
    assert r.request.retrieval_query == (proposed if expected == 1 else original)
