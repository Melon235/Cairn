import asyncio

import pytest
from stage10.runtime_harness import build_harness


@pytest.mark.asyncio
async def test_cancelled_in_callback_is_not_done_before_release():
    h = build_harness()
    await h.start()
    hit, go = asyncio.Event(), asyncio.Event()
    events = []

    async def hook():
        events.append("start")
        hit.set()
        await asyncio.wait_for(go.wait(), 3)
        events.append("end")

    h.coordinator._deps.on_shutdown_settled = hook
    first = asyncio.create_task(h.coordinator.shutdown())
    try:
        await asyncio.wait_for(hit.wait(), 2)
        other = asyncio.create_task(h.coordinator.shutdown())
        await asyncio.sleep(0)
        first.cancel("first")
        for _ in range(4):
            await asyncio.sleep(0)
        blocked = not first.done() and not other.done() and h.ownership.released == 0
        first.cancel("second")
        await asyncio.sleep(0)
    finally:
        go.set()
    with pytest.raises(asyncio.CancelledError) as observed:
        await first
    await asyncio.wait_for(other, 3)
    assert events == ["start", "end"] and blocked
    assert str(observed.value) == "first"
    assert h.close.calls == h.ownership.released == 1


@pytest.mark.asyncio
async def test_internal_cancel_retry_notifies_again_without_closing_again():
    h = build_harness()
    await h.start()
    calls = []

    async def hook():
        calls.append(h.ownership.released)
        if len(calls) == 1:
            raise asyncio.CancelledError("checkpoint")

    h.coordinator._deps.on_shutdown_settled = hook
    with pytest.raises(asyncio.CancelledError, match="checkpoint"):
        await h.coordinator.shutdown()
    assert h.ownership.released == 0
    await h.coordinator.shutdown()
    await h.coordinator.shutdown()
    assert (h.ownership.released, h.close.calls, calls) == (1, 1, [0, 0])


@pytest.mark.asyncio
async def test_failed_release_is_last_incomplete_phase():
    h = build_harness()
    await h.start()
    calls = []
    h.coordinator._deps.on_shutdown_settled = lambda: calls.append("notify")
    previous = h.ownership.release

    def release():
        calls.append("try")
        if calls.count("try") == 1:
            raise OSError("busy")
        previous()

    h.ownership.release = release
    with pytest.raises(OSError, match="busy"):
        await h.coordinator.shutdown()
    assert h.ownership.released == 0
    await h.coordinator.shutdown()
    assert (h.ownership.released, h.close.calls, calls) == (1, 1, ["notify", "try", "try"])


@pytest.mark.asyncio
async def test_ordinary_waiter_preserves_derived_cancellation_type_and_detail():
    class Interrupted(asyncio.CancelledError):
        pass

    h = build_harness()
    await h.start()

    async def interrupt():
        raise Interrupted("checkpoint error")

    h.coordinator._deps.on_shutdown_settled = interrupt
    with pytest.raises(Interrupted, match="checkpoint error"):
        await h.coordinator.shutdown()
    assert h.ownership.released == 0
    h.coordinator._deps.on_shutdown_settled = None
    await h.coordinator.shutdown()
    assert h.ownership.released == 1
