"""Observe the public boundary, without assuming that __aexit__ cannot yield."""

import asyncio

import pytest
from atlasrag.domain.errors import RuntimeShuttingDownError
from atlasrag.runtime.resources import ResourceGuard


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["close", "cancel", "snapshot"])
@pytest.mark.parametrize("when", ["queued", "returned", "entered"])
async def test_event_boundary(action, when, record_property):
    async with asyncio.timeout(3):
        guard = ResourceGuard(capacity=3)
        started, entered, leave = (asyncio.Event() for _ in range(3))
        order = []

        async def worker():
            started.set()
            try:
                async with guard.slot(units=2):
                    order.append("entered")
                    entered.set()
                    await leave.wait()
            except RuntimeShuttingDownError:
                return "rejected"
            return "done"

        async def observe():
            order.append(action)
            active = entered.is_set()
            state = guard.stats()
            record_property("active_at_observation", int(active))
            record_property("active_units", state["in_use"])
            assert state["waiting"] == int(not active)
            assert state["in_use"] in ({2} if active else {0, 3})
            if when != "returned":
                assert active == (when == "entered")
            if action == "close":
                await guard.begin_shutdown()
            elif action == "cancel":
                worker_task.cancel("observe")
            return active

        async with asyncio.TaskGroup() as group:
            async with guard.slot(units=3):
                worker_task = group.create_task(worker())
                await started.wait()
                assert not entered.is_set() and guard.stats()["waiting"] == 1
                if when == "queued":
                    observation = group.create_task(observe())
            if when == "entered":
                await entered.wait()
            active = await observation if when == "queued" else await observe()
            leave.set()
            if action == "cancel":
                with pytest.raises(asyncio.CancelledError, match="observe"):
                    await worker_task
                assert entered.is_set() == active
            elif action == "close" and not active:
                assert await worker_task == "rejected"
                assert not entered.is_set()
            else:
                assert await worker_task == "done"
                assert entered.is_set()
        record_property("order", ">".join(order))
        assert guard.stats() == dict(capacity=3, in_use=0, waiting=0, closed=action == "close")


@pytest.mark.asyncio
async def test_whole_prefix_without_another_release(record_property):
    guard = ResourceGuard(capacity=4)
    arrivals = []
    ready, leave = asyncio.Event(), asyncio.Event()

    async def request(name, units):
        async with guard.slot(units=units):
            arrivals.append(name)
            if len(arrivals) == 2:
                ready.set()
            await leave.wait()

    async with asyncio.timeout(3), asyncio.TaskGroup() as group:
        async with guard.slot(units=2):
            group.create_task(request("front", 3))
            group.create_task(request("second", 1))
            group.create_task(request("last", 1))
            await asyncio.sleep(0)
            assert guard.stats()["waiting"] == 3 and not arrivals
        record_property("count_returned", len(arrivals))
        await asyncio.sleep(0)
        record_property("count_once", len(arrivals))
        await ready.wait()
        record_property("count_ready", len(arrivals))
        assert arrivals == ["front", "second"]
        assert guard.stats() == dict(capacity=4, in_use=4, waiting=1, closed=False)
        leave.set()
    assert arrivals == ["front", "second", "last"]
    assert guard.stats() == dict(capacity=4, in_use=0, waiting=0, closed=False)
