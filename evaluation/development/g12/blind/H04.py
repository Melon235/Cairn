"""Temporal recognition through the read and completed-write boundaries."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from atlasrag.application.hashing import request_hash
from atlasrag.domain.enums import EvidenceType, RagCompletionStatus
from atlasrag.domain.requests import UserTurnRequest
from atlasrag.domain.results import FinalLocalCitation, FinalResponse, RagCoreResult
from atlasrag.repositories.postgres.records import RuntimeMetadata
from atlasrag.services.cache.policy import QueryCachePolicy
from atlasrag.services.cache.session import QueryCacheStatus, SessionQueryCache


def _result():
    citation = FinalLocalCitation(
        citation_id="L1",
        file_name="policy.md",
        relative_source_path="policy.md",
        evidence_type=EvidenceType.TEXT_PARENT,
    )
    return RagCoreResult(
        final_response=FinalResponse(answer_text="OK [L1].", citations=(citation,)),
        completion_status=RagCompletionStatus.SUCCESS,
    )


class _Storage:
    def __init__(self):
        self.entries = {}
        self.events = []
        self.policy = QueryCachePolicy(enabled=True)
        self.cache = SessionQueryCache(
            redis=self,
            uow_factory=self.unit,
            runtime_fingerprint="temporal",
            ttl_seconds=600,
            policy=self.policy,
            clock=lambda: datetime.now(UTC),
        )

    @asynccontextmanager
    async def unit(self):
        self.events.append("metadata")
        yield SimpleNamespace(runtime_metadata=self)

    async def get(self):
        return RuntimeMetadata()

    async def get_query(self, session_id, runtime, key):
        self.events.append(("read", key))
        return self.entries.get((session_id, runtime, key))

    async def put_query(self, session_id, runtime, key, value, *, ttl_seconds):
        self.events.append(("write", key))
        self.entries[session_id, runtime, key] = value


async def _exercise(storage, text, *, bypass):
    req = UserTurnRequest(session_id="sample", query=text)
    result = _result()
    storage.events.clear()
    cache, policy = storage.cache, storage.policy
    assert policy.request_is_cacheable(req) is (not bypass), text
    decision = policy.decide(req, result, web_invoked=False)
    assert decision.eligible is (not bypass), text
    value, status = await cache.lookup_with_status(req)
    assert value is None
    assert status is (QueryCacheStatus.BYPASSED if bypass else QueryCacheStatus.MISS)
    prepared = await cache.prepare(req, result, web_invoked=False)
    assert (prepared is None) is bypass
    stored = await cache.store(req, result, web_invoked=False)
    assert stored is (not bypass)
    assert req.query == text
    if bypass:
        assert decision.reason == "TIME_SENSITIVE"
        assert await cache.lookup(req) is None
        assert not storage.events, text
    else:
        assert await cache.lookup(req) == result.final_response
        assert ("read", request_hash(req)) in storage.events
        assert ("write", request_hash(req)) in storage.events


@pytest.mark.asyncio
async def test_nfkc_boundaries_and_mixed_separators_reach_all_cache_paths():
    storage = _Storage()
    for query in (
        "比较ＰＲＥＶＩＯＵＳ－ＴＨＲＥＥ\u2003QuarterS的记录",
        "éLaSt\u2028\t９９９-hours调整",
        "下次 next-one-year？",
        "按past 1-day分组",
        "未来\u2009半 个 季度",
        "近　两\t个 小时的数据",
        "上个十日趋势",
        "下个 １２３ 个 月指标",
        "过去半周收入",
        "过去 7 年结果",
    ):
        await asyncio.wait_for(_exercise(storage, query, bypass=True), 5)
    assert not storage.entries


@pytest.mark.asyncio
async def test_nearby_identifiers_remain_distinct_and_reusable():
    storage = _Storage()
    queries = (
        "last 4 days_old",
        "ｌａｓｔ ４ ｄａｙｓ＿ｏｌｄ",
        "compast-3-days",
        "_previous-two-weeks",
        "4next-2-days",
        "next-2-days9",
        "last 1.5 days",
        "past-0-hours",
        "past-01-hours",
        "past--3-days",
        "next- 3 weeks",
        "last three",
        "过去 ０９ 周",
        "未来十二个月",
        "下个半小时",
        "近 0 日",
        "过去 3.5 月",
        "过去 2 件",
        "近 3",
        "代码 12345",
    )
    for query in queries:
        await asyncio.wait_for(_exercise(storage, query, bypass=False), 5)
    assert len(storage.entries) == len(queries)


def test_legacy_bypasses_and_original_reason_precedence():
    policy = QueryCachePolicy(enabled=True)
    result = _result()
    for text in ("最近 0 份", "last 2024 documents", "明天的安排", "next 1 hour"):
        req = UserTurnRequest(session_id="s", query=text)
        unsafe = UserTurnRequest(session_id="s:1", query=text)
        assert policy.decide(req, result, web_invoked=True).reason == "TIME_SENSITIVE"
        assert (
            policy.decide(unsafe, result, web_invoked=False).reason
            == "UNSAFE_CACHE_KEY_COMPONENT"
        )
        assert policy.decide(unsafe, result).reason == "UNKNOWN_WEB_PROVENANCE"
        disabled = QueryCachePolicy(enabled=False)
        assert disabled.decide(unsafe, result, web_invoked=True).reason == "CACHE_DISABLED"


class _DelayedStore(_Storage):
    def __init__(self, created, *, fenced=False, enabled=True):
        super().__init__()
        self.now = created
        self.samples, self.writes = [], []
        self.ack = True
        if fenced:
            self.get_query_write_fence = self._fence
            self.put_fenced_query = self._put_fenced
        self.cache = SessionQueryCache(
            redis=self,
            uow_factory=self.unit,
            runtime_fingerprint="later",
            ttl_seconds=60,
            policy=QueryCachePolicy(enabled=enabled),
            clock=self._sample,
            require_write_fence=fenced,
        )

    def _sample(self):
        self.samples.append(self.now)
        return self.now

    async def _fence(self):
        return "generation-A"

    async def _put_fenced(self, session_id, runtime, key, value, *, ttl_seconds, write_fence):
        self.writes.append((session_id, runtime, key, value, ttl_seconds, write_fence))
        return self.ack

    async def put_query(self, session_id, runtime, key, value, *, ttl_seconds):
        self.writes.append((session_id, runtime, key, value, ttl_seconds, None))

    async def prepare(self):
        request = UserTurnRequest(session_id="s", query="ｌａｓｔ ４ ｄａｙｓ＿ｏｌｄ")
        prepared = await self.cache.prepare(request, _result(), web_invoked=False)
        assert prepared is not None
        self.samples.clear()
        return prepared


@pytest.mark.asyncio
async def test_commit_rechecks_prepared_requests_even_across_cache_instances():
    from dataclasses import replace

    from atlasrag.services.cache.session import CacheCommitOutcome

    created = datetime(2026, 7, 3, 12, tzinfo=UTC)
    async with asyncio.timeout(5):
        for fenced in (False, True):
            target = _DelayedStore(created, fenced=fenced)
            prepared = await target.prepare()
            for session, query in (
                ("s", "过去 半 个 季度"),
                ("s", "汇总ＮＥＸＴ－２－ＷＥＥＫＳ的计划"),
                ("unsafe:s", "review"),
            ):
                old = replace(
                    prepared, request=UserTurnRequest(session_id=session, query=query)
                )
                assert await target.cache.commit(old) is CacheCommitOutcome.BYPASSED
            disabled = _DelayedStore(created, fenced=fenced, enabled=False)
            assert await disabled.cache.commit(prepared) is CacheCommitOutcome.BYPASSED
            assert not disabled.writes and not target.writes


@pytest.mark.asyncio
async def test_age_is_elapsed_utc_time_across_repeated_local_hour_and_uses_one_sample():
    from zoneinfo import ZoneInfo

    from atlasrag.services.cache.session import CacheCommitOutcome

    zone = ZoneInfo("America/New_York")
    created = datetime(2026, 11, 1, 1, 59, 40, 800000, tzinfo=zone, fold=0)
    now = datetime(2026, 11, 1, 1, 0, 1, 700000, tzinfo=zone, fold=1)
    # The wall clock moved back but 20.9 seconds elapsed in UTC.
    async with asyncio.timeout(5):
        for fenced in (False, True):
            store = _DelayedStore(created, fenced=fenced)
            prepared = await store.prepare()
            before = (
                prepared.request.model_dump(),
                prepared.payload.model_dump(),
                prepared.write_fence,
            )
            store.now = now
            assert await store.cache.commit(prepared) is CacheCommitOutcome.STORED
            assert len(store.samples) == 1
            fence = "generation-A" if fenced else None
            assert store.writes == [
                ("s", "later", request_hash(prepared.request), prepared.payload, 40, fence)
            ]
            assert before == (
                prepared.request.model_dump(),
                prepared.payload.model_dump(),
                prepared.write_fence,
            )


@pytest.mark.asyncio
async def test_invalid_clock_and_both_sides_of_expiry_before_either_transport():
    from datetime import timedelta

    from atlasrag.services.cache.session import CacheCommitOutcome

    start = datetime(2026, 6, 1, 23, 59, 30, 300000, tzinfo=UTC)
    async with asyncio.timeout(5):
        for fenced in (False, True):
            store = _DelayedStore(start, fenced=fenced)
            prepared = await store.prepare()
            for invalid in (
                start.replace(tzinfo=None),
                start - timedelta(microseconds=1),
                start + timedelta(seconds=60),
                start + timedelta(days=1),
            ):
                store.now = invalid
                store.samples.clear()
                assert await store.cache.commit(prepared) is CacheCommitOutcome.BYPASSED
                assert len(store.samples) == 1 and not store.writes
            for age, ttl in ((0, 60), (999999, 60), (1000000, 59), (59999999, 1)):
                store.now = start + timedelta(microseconds=age)
                store.samples.clear()
                assert await store.cache.commit(prepared) is CacheCommitOutcome.STORED
                assert len(store.samples) == 1 and store.writes[-1][4] == ttl


@pytest.mark.asyncio
async def test_fenced_receipts_and_cancelled_commit_settle_the_shortened_write():
    from datetime import timedelta

    from atlasrag.services.cache.session import CacheCommitOutcome

    start = datetime(2026, 6, 1, tzinfo=UTC)
    store = _DelayedStore(start, fenced=True)
    prepared = await asyncio.wait_for(store.prepare(), 5)
    store.now = start + timedelta(seconds=54, microseconds=460000)
    for ack, expected in (
        (False, CacheCommitOutcome.BYPASSED),
        (None, CacheCommitOutcome.UNKNOWN),
    ):
        store.ack = ack
        assert await asyncio.wait_for(store.cache.commit(prepared), 5) is expected
        assert store.writes[-1][4:] == (6, "generation-A")

    entered, release = asyncio.Event(), asyncio.Event()
    settled = []

    async def pause(*args, **kwargs):
        entered.set()
        await asyncio.wait_for(release.wait(), 10)
        settled.append((kwargs["ttl_seconds"], kwargs["write_fence"]))
        return True

    store.put_fenced_query = pause
    task = asyncio.create_task(store.cache.commit(prepared))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
    finally:
        release.set()
        (outcome,) = await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 5)
    assert isinstance(outcome, asyncio.CancelledError)
    assert settled == [(6, "generation-A")]
