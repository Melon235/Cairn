"""Lossless protected token sets and bounded provider output handling."""

import asyncio
from datetime import UTC, datetime

import pytest
from atlasrag.domain.errors import DependencyUnavailableError, ProviderResponseError
from atlasrag.domain.requests import QueryFilters, UserTurnRequest
from atlasrag.services.rag_core.query import (
    QueryConstructionResult,
    QueryConstructionService,
    QueryRewriteOutput,
    protected_terms,
)


@pytest.mark.parametrize(
    "s,result",
    [
        ("请看ERR-301和aV1.3.PDF最新规则", ("av1.3.pdf", "err-301")),
        ("TS-02.MD x::y::Z9. 手册2.10.3更新", ("2.10.3", "ts-02.md", "x::y::z9")),
        (" A::B_X 与 a::b_x / Case_Name 和 12.0...", ("12.0", "a::b_x", "case_name")),
        ("err-10v 4.3.rc1 abc-1_2 stub.pdf.zz abc::9v", ()),
        ("ıD-33 éXX-42、a_b-- broken .x.Md.", ("x.md", "xx-42")),
        (
            "表LOGs-2.XLSX与Manual_v3.2.DocX以及aa.TXT",
            ("aa.txt", "logs-2.xlsx", "manual_v3.2.docx"),
        ),
        (
            "文件：foo.pdf，test.txt. ...Q2_3.../opt/abc.md",
            ("abc.md", "foo.pdf", "q2_3", "test.txt"),
        ),
    ],
)
def test_surfaces(s, result):
    assert protected_terms(s) == result


class Provider:
    def __init__(self, *out):
        self.values = list(out)
        self.calls = []

    async def rewrite(self, query, **opts):
        self.calls.append((query, opts))
        value = self.values.pop(0)
        if isinstance(value, BaseException):
            raise value
        return QueryRewriteOutput(retrieval_query=value) if isinstance(value, str) else value


async def run(raw, *values):
    req = UserTurnRequest(session_id="s", query=raw, filters=QueryFilters(sheet_name="tab"))
    p = Provider(*values)
    out = await QueryConstructionService(
        provider=p, clock=lambda: datetime(2026, 10, 1, tzinfo=UTC), max_attempts=len(values)
    ).construct(req)
    assert out.request.original_query == raw and out.request.filters == req.filters
    assert len(p.calls) == out.attempts and all(c[0] == raw for c in p.calls)
    return out


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw,bad",
    [
        ("ERR-2", "ERR-22"),
        ("2.3", "12.3"),
        ("a::b", "a::b::c"),
        ("a_b", "a_bc"),
        ("q.md", "faq.md"),
        ("查XY-3文档", "XY-4, TT-3"),
    ],
)
async def test_replace(raw, bad):
    out = await run(raw, bad, "  " + raw.lower() + " " + raw + "  ")
    assert out.attempts == 2 and not out.used_fallback
    assert out.request.retrieval_query == raw.lower() + " " + raw
    assert out.attempt_reasons == ("MISSING", "ACCEPTED")


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", ["正常查询", "abc.pdf"])
async def test_extra(raw):
    out = await run(raw, raw + " KQ-73", raw + " 中文A::B.")
    assert out.used_fallback and out.request.retrieval_query == raw
    assert out.attempt_reasons == ("EXTRA", "EXTRA")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        None,
        {"retrieval_query": "ok"},
        QueryRewriteOutput.model_construct(retrieval_query="\ud800"),
        QueryRewriteOutput.model_construct(retrieval_query=56),
        QueryRewriteOutput.model_construct(retrieval_query=" "),
    ],
)
async def test_invalid(bad):
    out = await run("概览", DependencyUnavailableError(), bad, "  valid  ")
    assert not out.used_fallback and out.request.retrieval_query == "valid"
    assert out.attempt_reasons == ("DEPENDENCY", "INVALID", "ACCEPTED")


@pytest.mark.asyncio
async def test_mixed_failure():
    out = await run("  ERR-41  ", ProviderResponseError(), "\udc02", "ERR-42")
    assert out.used_fallback and out.request.retrieval_query == "  ERR-41  "
    assert out.attempt_reasons == ("INVALID", "INVALID", "MISSING")
    assert QueryConstructionResult(out.request, 3, True).attempt_reasons == ()


@pytest.mark.asyncio
async def test_cancel():
    with pytest.raises(asyncio.CancelledError):
        await run("a.md", asyncio.CancelledError(), "a.md")


@pytest.mark.asyncio
async def test_whitespace_retries():
    p = Provider("   ", "ERR-104 manual")
    out = await QueryConstructionService(
        provider=p, clock=lambda: datetime(2026, 10, 1, tzinfo=UTC)
    ).construct(UserTurnRequest(session_id="s", query="ERR-104"))
    assert out.attempts == 2 and not out.used_fallback
    assert out.request.retrieval_query == "ERR-104 manual" and p.calls[0] == p.calls[1]
