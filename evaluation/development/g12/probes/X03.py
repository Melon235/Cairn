import asyncio

import pytest
from atlasrag.domain.errors import RuntimeShuttingDownError
from atlasrag.runtime.resources import ResourceGuard


async def enter(guard, name, log, units=1):
    async with guard.slot(units=units):
        log.append(name)


@pytest.mark.asyncio
@pytest.mark.parametrize("closing", [False, True])
async def test_middle_cancellation_preserves_live_order_or_rejects_now(closing):
    g = ResourceGuard(capacity=1)
    log = []
    workers = []
    async with g.slot():
        for key in ("a", "b", "c"):
            workers.append(asyncio.create_task(enter(g, key, log)))
            await asyncio.sleep(0)
        workers[1].cancel("middle")
        await asyncio.gather(workers[1], return_exceptions=True)
        if closing:
            await g.begin_shutdown()
            _, pending = await asyncio.wait(workers, timeout=1)
            early = not pending
    result = await asyncio.wait_for(asyncio.gather(*workers, return_exceptions=True), 2)
    assert isinstance(result[1], asyncio.CancelledError)
    if closing:
        assert early and not log
        assert all(isinstance(result[i], RuntimeShuttingDownError) for i in (0, 2))
    else:
        assert log == ["a", "c"] and result[0] is result[2] is None
    assert g.stats()["in_use"] == g.stats()["waiting"] == 0


@pytest.mark.asyncio
async def test_release_queues_shutdown_before_grant():
    g = ResourceGuard(capacity=2)
    seen = []
    async with g.slot(units=2):
        worker = asyncio.create_task(enter(g, 1, seen, 2))
        await asyncio.sleep(0)
        closer = asyncio.create_task(g.begin_shutdown())
    result = await asyncio.wait_for(asyncio.gather(worker, closer, return_exceptions=True), 2)
    assert not seen and isinstance(result[0], RuntimeShuttingDownError)


@pytest.mark.asyncio
async def test_awake_cancellation_does_not_consume_a_unit():
    g = ResourceGuard(capacity=2)
    seen = []
    sampled = []
    async with g.slot(units=2):
        task = asyncio.create_task(enter(g, 1, seen, 1))
        await asyncio.sleep(0)

        def stop():
            sampled.append(g.stats())
            task.cancel("late")

        asyncio.get_running_loop().call_soon(stop)
    with pytest.raises(asyncio.CancelledError, match="late"):
        await task
    assert not seen
    (snap,) = sampled
    assert snap["in_use"] in (0, 2)
    assert snap == dict(capacity=2, in_use=snap["in_use"], waiting=1, closed=False)
    assert g.stats()["waiting"] == 0
    async with asyncio.timeout(2):
        async with g.slot(units=2):
            assert g.stats()["in_use"] == 2
