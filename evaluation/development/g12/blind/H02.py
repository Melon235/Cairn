"""Cancellation belongs to one observer, and completion belongs to a shutdown phase."""

import asyncio
from types import SimpleNamespace

import pytest
from atlasrag.domain.errors import RuntimeShuttingDownError
from atlasrag.runtime.coordinator import ApplicationCoordinator, CoordinatorDependencies
from atlasrag.runtime.gate import RuntimeGate
from atlasrag.runtime.tasks import InFlightTaskRegistry


def _coordinator(events, callback, *, release=None, close=None):
    async def guards():
        events.append("guards")

    async def resources():
        events.append("close")

    deps = CoordinatorDependencies(
        ownership=SimpleNamespace(release=release or (lambda: events.append("release"))),
        gate=RuntimeGate(),
        tasks=InFlightTaskRegistry(),
        health=None,
        freshness=None,
        maintenance=None,
        retrieval=None,
        reconcile=None,
        source_safety=None,
        verify=None,
        begin_guard_shutdown=guards,
        close_resources=close or resources,
        on_shutdown_settled=callback,
        shutdown_timeout_seconds=1,
    )
    return ApplicationCoordinator(deps)


async def _observe(coordinator, joined):
    joined.set()
    try:
        await coordinator.shutdown()
    except (Exception, asyncio.CancelledError) as error:
        # gather(return_exceptions=True) can erase a cancelled task's message.
        return type(error), str(error)
    return "ok"


async def _join(coordinator, jobs):
    joined = asyncio.Event()
    task = asyncio.create_task(_observe(coordinator, joined))
    jobs.append(task)
    await asyncio.wait_for(joined.wait(), 5)
    return task


@pytest.mark.asyncio
async def test_failure_fans_out_even_to_waiters_joining_during_settlement():
    entered, resume = asyncio.Event(), asyncio.Event()
    events, jobs = [], []

    async def hook():
        events.append("receipt")
        if events.count("receipt") == 1:
            entered.set()
            await asyncio.wait_for(resume.wait(), 10)
            raise LookupError("receipt unavailable")

    coordinator = _coordinator(events, hook)
    try:
        first = await _join(coordinator, jobs)
        await asyncio.wait_for(entered.wait(), 5)
        await _join(coordinator, jobs)
        first.cancel("operator A")
        await asyncio.sleep(0)
        await _join(coordinator, jobs)
        first.cancel("operator B")
        await asyncio.sleep(0)
        assert not any(task.done() for task in jobs)
        assert not coordinator._shutdown_done
        with pytest.raises(RuntimeShuttingDownError):
            await asyncio.wait_for(coordinator.gate.acquire_query(), 5)
    finally:
        resume.set()
        results = await asyncio.wait_for(asyncio.gather(*jobs), 5)
    assert results == [
        (asyncio.CancelledError, "operator A"),
        (LookupError, "receipt unavailable"),
        (LookupError, "receipt unavailable"),
    ]
    assert events == ["guards", "close", "receipt"]
    assert not coordinator._shutdown_done
    await asyncio.wait_for(coordinator.shutdown(), 5)
    assert events == ["guards", "close", "receipt", "receipt", "release"]


@pytest.mark.asyncio
async def test_internal_cancellation_is_visible_to_every_uncancelled_observer():
    events, jobs = [], []
    entered, resume = asyncio.Event(), asyncio.Event()

    async def close():
        events.append("close")
        if events.count("close") == 1:
            entered.set()
            await asyncio.wait_for(resume.wait(), 10)
            raise asyncio.CancelledError("driver stopped")

    coordinator = _coordinator(events, lambda: events.append("receipt"), close=close)
    try:
        await _join(coordinator, jobs)
        await asyncio.wait_for(entered.wait(), 5)
        await _join(coordinator, jobs)
        third = await _join(coordinator, jobs)
        third.cancel("external")
        await asyncio.sleep(0)
    finally:
        resume.set()
        results = await asyncio.wait_for(asyncio.gather(*jobs), 5)
    assert results == [
        (asyncio.CancelledError, "driver stopped"),
        (asyncio.CancelledError, "driver stopped"),
        (asyncio.CancelledError, "external"),
    ]
    assert not coordinator._shutdown_done
    assert events == ["guards", "close"]
    await asyncio.wait_for(coordinator.shutdown(), 5)
    assert events == ["guards", "close", "close", "receipt", "release"]


@pytest.mark.asyncio
async def test_all_cancelled_waiters_observe_completion_before_propagating():
    events, jobs = [], []
    entered, resume = asyncio.Event(), asyncio.Event()

    async def hook():
        entered.set()
        await asyncio.wait_for(resume.wait(), 10)
        events.append("receipt")

    coordinator = _coordinator(events, hook)
    try:
        await _join(coordinator, jobs)
        await asyncio.wait_for(entered.wait(), 5)
        await _join(coordinator, jobs)
        for i, task in enumerate(jobs):
            task.cancel(f"stop {i}")
        await asyncio.sleep(0)
        for task in jobs:
            task.cancel("again")
        await asyncio.sleep(0)
        assert not any(task.done() for task in jobs)
        assert not coordinator._shutdown_done
    finally:
        resume.set()
        results = await asyncio.wait_for(asyncio.gather(*jobs), 5)
    assert results == [(asyncio.CancelledError, "stop 0"), (asyncio.CancelledError, "stop 1")]
    assert coordinator._shutdown_done
    assert events == ["guards", "close", "receipt", "release"]
    await asyncio.wait_for(coordinator.shutdown(), 5)
    assert events.count("release") == 1


@pytest.mark.asyncio
async def test_sync_callback_retried_then_successful_receipt_survives_release_failure():
    events = []

    def hook():
        events.append("receipt")
        assert not coordinator._shutdown_done
        if events.count("receipt") == 1:
            raise ValueError("receipt failed")

    def release():
        events.append("release")
        assert not coordinator._shutdown_done
        if events.count("release") == 1:
            raise OSError("release failed")

    coordinator = _coordinator(events, hook, release=release)
    with pytest.raises(ValueError, match="receipt failed"):
        await asyncio.wait_for(coordinator.shutdown(), 5)
    assert not coordinator._shutdown_done
    assert events == ["guards", "close", "receipt"]
    with pytest.raises(OSError, match="release failed"):
        await asyncio.wait_for(coordinator.shutdown(), 5)
    assert not coordinator._shutdown_done
    await asyncio.wait_for(coordinator.shutdown(), 5)
    await asyncio.wait_for(coordinator.shutdown(), 5)
    assert coordinator._shutdown_done
    assert events == ["guards", "close", "receipt", "receipt", "release", "release"]
