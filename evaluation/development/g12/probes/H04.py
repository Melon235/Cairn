import pytest
from atlasrag.domain.requests import UserTurnRequest
from atlasrag.services.cache.policy import QueryCachePolicy
from stage8 import test_boundary_cache as base


@pytest.mark.asyncio
async def test_bypass_lookup_and_store_control():
    for query, hit in [
        ("过去7天的工单", False),
        ("last 7 days", False),
        ("last_7_days_total", True),
        ("last 7 days_old", True),
    ]:
        redis = base.FakeRedis()
        client = base.cache(redis, base.FakeFactory())
        req = UserTurnRequest(session_id="demo", query=query)
        await client.lookup(req)
        assert await client.store(req, base.core_result(), web_invoked=False) is hit
        assert (redis.gets, redis.puts) == (int(hit), int(hit))
        decision = QueryCachePolicy(enabled=True).decide(
            req, base.core_result(), web_invoked=False
        )
        assert decision.eligible is hit
        if not hit:
            assert decision.reason == "TIME_SENSITIVE"


@pytest.mark.parametrize(
    "text",
    [
        "近 ９９９ 个 小时数据",
        "请求ＰＲＥＶＩＯＵＳ－Ｔｗｏ-days记录",
        "next\tthree MONTHS",
        "未来 半 个 年",
        "上个两季度",
        "近十日",
        "last-1-week",
        "ＰＡＳＴ７年",
        "过去年",
        "最近0天",
    ],
)
def test_new_and_legacy_windows(text):
    req = UserTurnRequest(session_id="demo", query=text)
    expected = text == "ＰＡＳＴ７年"
    assert QueryCachePolicy(enabled=True).request_is_cacheable(req) is expected


@pytest.mark.parametrize(
    "text",
    [
        "过去月",
        "近0天",
        "上个半小时",
        "未来01天",
        "近1.2日",
        "compast-3-days",
        "last--2-hours",
        "last 7 days_",
        "next two-weekly",
        "last-00-day",
        "next 3.5 month",
        "_past 6 hours",
    ],
)
def test_negative_windows(text):
    assert QueryCachePolicy(enabled=True).request_is_cacheable(
        UserTurnRequest(session_id="demo", query=text)
    )


@pytest.mark.asyncio
async def test_existing_write_cannot_bypass_temporal_policy_or_restart_its_clock():
    from datetime import UTC, datetime, timedelta

    from atlasrag.providers.cache.models import CachedQueryResult
    from atlasrag.services.cache.session import CacheCommitOutcome, PreparedCacheWrite

    seen = []

    class Redis:
        async def put_query(self, *args, ttl_seconds):
            seen.append(ttl_seconds)

    cache = base.cache(Redis(), base.FakeFactory())
    now = datetime(2026, 11, 14, tzinfo=UTC)

    async def delayed(text, seconds):
        return await cache.commit(
            PreparedCacheWrite(
                request=UserTurnRequest(session_id="ss", query=text),
                payload=CachedQueryResult(
                    created_at=now - timedelta(seconds=seconds),
                    final_response=base.final_response(),
                ),
            )
        )

    assert await delayed("past-1-day", 1) is CacheCommitOutcome.BYPASSED
    assert await delayed("query", 60) is CacheCommitOutcome.BYPASSED
    assert await delayed("query", -0.01) is CacheCommitOutcome.BYPASSED
    assert await delayed("query", 58.99) is CacheCommitOutcome.STORED
    assert seen == [2]


def test_letter_after_window_is_not_ascii():
    assert not QueryCachePolicy(enabled=True).request_is_cacheable(
        UserTurnRequest(session_id="ss", query="last 3 daysİ")
    )


@pytest.mark.asyncio
async def test_local_offsets_outside_iso_utc_calendar_still_have_a_duration():
    from datetime import UTC, datetime, timedelta, timezone

    from atlasrag.providers.cache.models import CachedQueryResult
    from atlasrag.services.cache.session import (
        CacheCommitOutcome,
        PreparedCacheWrite,
        SessionQueryCache,
    )

    redis = base.FakeRedis()
    prepared = PreparedCacheWrite(
        request=UserTurnRequest(session_id="ss", query="service manual"),
        payload=CachedQueryResult(
            created_at=datetime(2026, 11, 14, tzinfo=UTC),
            final_response=base.final_response(),
        ),
    )
    for now in (
        datetime.max.replace(tzinfo=timezone(-timedelta(hours=1))),
        datetime.min.replace(tzinfo=timezone(timedelta(hours=1))),
    ):
        cache = SessionQueryCache(
            redis=redis,
            uow_factory=base.FakeFactory(),
            runtime_fingerprint="runtime",
            ttl_seconds=60,
            policy=QueryCachePolicy(enabled=True),
            clock=lambda t=now: t,
        )
        assert await cache.commit(prepared) is CacheCommitOutcome.BYPASSED
    assert redis.puts == 0
