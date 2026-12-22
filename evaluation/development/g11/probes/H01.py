"""Shared stream progress across producer threads, via public channel operations."""

import asyncio
import json
import threading

import pytest
from atlasrag.domain.observation import ObservationStage, ProductionObservation
from atlasrag.server.config import ServerConfig
from atlasrag.server.events import StreamChannel

pytestmark = pytest.mark.asyncio


def fresh(admit=True):
    c = StreamChannel(
        session_id="web_chan",
        server_config=ServerConfig(sse_queue_maxsize=16, max_progress_event_bytes=256),
    )
    if admit:
        c.mark_admitted("ticket")
    c.clear_wakeup()
    return c


def send(c, n, trace="ticket", status="OK"):
    c.observe(
        ProductionObservation(
            stage=ObservationStage.DENSE, status=status, invocation_id=trace, attempt_index=n
        )
    )


def worker(fn, *args):
    errors = []

    def work():
        try:
            fn(*args)
        except BaseException as e:
            errors.append(e)

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(1)
    assert not t.is_alive() and not errors, errors


def read(c):
    out = []
    while (frame := c.pop_progress_nowait()) is not None:
        out.append(json.loads(frame.split(b"data: ", 1)[1])["attempt"])
    return out


def done(c, msg="end"):
    c.publish_error_payload(error_code="INTERNAL_ERROR", message=msg)


async def test_visibility():
    c = fresh()
    worker(send, c, 73)
    assert c.has_pending_progress()
    assert read(c) == [73] and c.pending_cross_thread_count == 0
    await asyncio.sleep(0)
    assert not c.has_pending_progress()


@pytest.mark.parametrize("quota", [4, 16, 17, 37])
async def test_budget(quota):
    c = fresh()
    for i in range(1, quota + 1):
        if i % 2:
            worker(send, c, i)
        else:
            send(c, i)
    kept = list(range(max(1, quota - 15), quota + 1))
    assert c.dropped_progress_count == quota - len(kept)
    assert c.pending_cross_thread_count == sum(i % 2 for i in kept)
    assert c.scheduled_wakeups_count == 1
    await asyncio.wait_for(c.wait_wakeup(), 1)
    await asyncio.sleep(0)
    assert read(c) == kept
    assert c.progress_stats() == dict(
        accepted=quota, delivered=len(kept), buffered=0, overflow=quota - len(kept), discarded=0
    )


@pytest.mark.parametrize("threaded", [True, False])
async def test_mixed_terminal(threaded):
    c = fresh()
    send(c, 1)
    worker(send, c, 9)
    send(c, 2)
    worker(send, c, 8)
    worker(done, c) if threaded else done(c)
    assert c.pending_cross_thread_count == 0
    worker(send, c, 3)
    done(c, "late")
    assert read(c) == [1, 9, 2, 8]
    await asyncio.sleep(0)
    assert b'"end"' in c.terminal_frame and not c.has_pending_progress()


async def test_thread_terminal_wakes_waiter():
    c = fresh()
    waiting = asyncio.create_task(c.wait_wakeup())
    await asyncio.sleep(0)
    worker(done, c)
    await asyncio.wait_for(waiting, 1)
    assert c.terminal_frame is not None


async def test_close():
    c = fresh()
    send(c, 1)
    worker(send, c, 2)
    c.close()
    c.close()
    done(c)
    await asyncio.sleep(0)
    assert read(c) == [] and c.terminal_frame is None
    assert c.progress_stats() == dict(
        accepted=2, delivered=0, buffered=0, overflow=0, discarded=2
    )


async def test_ledger():
    c = fresh(False)
    send(c, 1)
    c.mark_admitted("ticket")
    send(c, 2, "other")
    send(c, 3, status="IGNORED")
    worker(send, c, 4)
    saved = c.progress_stats()
    assert saved == dict(accepted=1, delivered=0, buffered=1, overflow=0, discarded=0)
    saved["buffered"] = 75
    assert read(c) == [4]
    send(c, 5)
    done(c)
    frame = c.terminal_frame
    send(c, 6)
    c.close()
    assert c.terminal_frame == frame and frame
    assert c.progress_stats() == dict(
        accepted=2, delivered=1, buffered=0, overflow=0, discarded=1
    )


async def test_terminal_during_burst():
    c = fresh()
    worker(lambda: [send(c, i) for i in range(1, 21)])
    done(c)
    await asyncio.sleep(0)
    assert read(c) == list(range(5, 21))
    assert c.pending_cross_thread_count == 0 and c.terminal_frame.startswith(b"event: error")
