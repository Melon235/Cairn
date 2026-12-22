"""ResourceGuard accounting while requests move from the queue into slots."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from atlasrag.domain.errors import RuntimeShuttingDownError
from atlasrag.runtime.resources import GuardedEmbeddingProvider, ResourceGuard


def _stats(guard, used, waiting, *, closed=False):
    snapshot = guard.stats()
    expected = dict(capacity=guard.capacity, in_use=used, waiting=waiting, closed=closed)
    assert isinstance(snapshot, dict) and snapshot == expected
    assert snapshot["closed"] is closed
    snapshot.clear()
    assert guard.stats() == expected


@asynccontextmanager
async def _queue():
    jobs = []

    async def enqueue(guard, units):
        started, entered, leave = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def hold():
            started.set()
            async with guard.slot(units=units):
                entered.set()
                await asyncio.wait_for(leave.wait(), 10)

        task = asyncio.create_task(hold())
        jobs.append((task, leave))
        await asyncio.wait_for(started.wait(), 5)
        return SimpleNamespace(task=task, entered=entered, leave=leave)

    try:
        async with asyncio.timeout(5):
            yield enqueue
    finally:
        for task, leave in jobs:
            leave.set()
            if not task.done():
                task.cancel()
        await asyncio.wait_for(asyncio.gather(*(t for t, _ in jobs), return_exceptions=True), 5)


@pytest.mark.asyncio
async def test_head_blocks_smaller_requests_then_cancellation_admits_every_fitting_request():
    guard = ResourceGuard(capacity=5)
    async with _queue() as enqueue:
        async with guard.slot(units=2):
            head = await enqueue(guard, 4)
            first = await enqueue(guard, 2)
            middle = await enqueue(guard, 1)
            second = await enqueue(guard, 1)
            tail = await enqueue(guard, 1)
            _stats(guard, 2, 5)
            middle.task.cancel("skip middle")
            with pytest.raises(asyncio.CancelledError, match="skip middle"):
                await middle.task
            _stats(guard, 2, 4)
            assert not any(w.entered.is_set() for w in (first, second, tail))
            head.task.cancel("skip head")
            with pytest.raises(asyncio.CancelledError, match="skip head"):
                await head.task
            await asyncio.gather(first.entered.wait(), second.entered.wait())
            assert not tail.entered.is_set()
            _stats(guard, 5, 1)
            first.task.cancel("cancel holder")
            with pytest.raises(asyncio.CancelledError, match="cancel holder"):
                await first.task
            await tail.entered.wait()
            _stats(guard, 4, 0)
            tail.leave.set()
            second.leave.set()
            await asyncio.gather(second.task, tail.task)
            _stats(guard, 2, 0)
        _stats(guard, 0, 0)


@pytest.mark.asyncio
async def test_release_and_cancel_before_entry_return_whole_reservation():
    guard = ResourceGuard(capacity=3)
    async with _queue() as enqueue:
        async with guard.slot(units=3):
            front = await enqueue(guard, 2)
            next_request = await enqueue(guard, 3)
            _stats(guard, 3, 2)
            loop = asyncio.get_running_loop()
            samples = []

            def sample_and_cancel():
                try:
                    samples.append(
                        (
                            dict(guard.stats()),
                            front.entered.is_set(),
                            next_request.entered.is_set(),
                        )
                    )
                finally:
                    front.task.cancel("reserved")

            # Queue this before release can schedule either waiter's entry.
            loop.call_soon(sample_and_cancel)
        with pytest.raises(asyncio.CancelledError) as cancelled:
            await front.task
        assert cancelled.value.args == ("reserved",)
        ((snapshot, front_entered, next_entered),) = samples
        assert not front_entered and not next_entered
        assert snapshot in (
            dict(capacity=3, in_use=3, waiting=2, closed=False),
            dict(capacity=3, in_use=0, waiting=2, closed=False),
        )
        assert not front.entered.is_set()
        await next_request.entered.wait()
        _stats(guard, 3, 0)
        next_request.leave.set()
        await next_request.task
        _stats(guard, 0, 0)


@pytest.mark.asyncio
async def test_shutdown_rejects_waiters_without_waiting_for_a_live_holder():
    guard = ResourceGuard(capacity=4)
    async with _queue() as enqueue:
        async with guard.slot(units=3):
            front = await enqueue(guard, 4)
            back = await enqueue(guard, 1)
            _stats(guard, 3, 2)
            await guard.begin_shutdown()
            await guard.begin_shutdown()
            for worker in (front, back):
                with pytest.raises(RuntimeShuttingDownError):
                    await worker.task
                assert not worker.entered.is_set()
            _stats(guard, 3, 0, closed=True)
            with pytest.raises(RuntimeShuttingDownError):
                async with guard.slot():
                    pytest.fail("new holder entered a closed guard")
        _stats(guard, 0, 0, closed=True)


@pytest.mark.asyncio
async def test_shutdown_queued_before_wakeup_catches_a_released_waiter():
    guard = ResourceGuard(capacity=1)
    async with _queue() as enqueue:
        async with guard.slot():
            worker = await enqueue(guard, 1)
            shutdown = asyncio.create_task(guard.begin_shutdown())
        try:
            await shutdown
            with pytest.raises(RuntimeShuttingDownError):
                await worker.task
            assert not worker.entered.is_set()
            _stats(guard, 0, 0, closed=True)
        finally:
            if not shutdown.done():
                shutdown.cancel()
            await asyncio.gather(shutdown, return_exceptions=True)


@pytest.mark.asyncio
async def test_strict_request_size_and_provider_exception_reclaim_the_same_capacity():
    class Units(int):
        pass

    for invalid in (Units(1), False, True, "2", 1.0, 0, -1):
        with pytest.raises(ValueError):
            ResourceGuard(capacity=invalid)
    guard = ResourceGuard(capacity=2)
    async with asyncio.timeout(5):
        for invalid in (Units(1), True, 0, -1, 3, 1.0, "1", None):
            with pytest.raises(ValueError):
                async with guard.slot(units=invalid):
                    pytest.fail("invalid request acquired a slot")
            _stats(guard, 0, 0)

        class Embedding:
            async def embed_query(self, query):
                _stats(guard, 1, 0)
                raise LookupError(query)

        with pytest.raises(LookupError, match="injected"):
            await GuardedEmbeddingProvider(Embedding(), guard).embed_query("injected")
        async with guard.slot(units=2):
            _stats(guard, 2, 0)
        _stats(guard, 0, 0)
