"""Waiters bind to one operation across admission, cancellation, and completion."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from atlasrag.runtime.modes import RuntimeMode
from atlasrag.server.config import ServerConfig
from atlasrag.server.errors import ServerHttpError, TransportErrorCode
from atlasrag.server.operations import MaintenanceOperationRegistry
from atlasrag.server.schemas import OperationKind
from atlasrag.server.schemas import OperationStatus as Status
from atlasrag.server.service import ApplicationServerService
from atlasrag.services.sync.models import SyncResult
from stage11.conftest import sample_runtime_config

pytestmark = pytest.mark.asyncio


class Host:
    def __init__(self):
        self.gate = SimpleNamespace(mode=RuntimeMode.SERVING)
        self.running = asyncio.Event()
        self.proceed = asyncio.Event()
        self.release = asyncio.Event()
        self.fail = None

    async def run_maintenance(self, *, on_draining):
        self.running.set()
        await self.proceed.wait()
        if self.fail == "before":
            raise ValueError()
        on_draining()
        await self.release.wait()
        if self.fail == "after":
            raise RuntimeError()
        if self.fail == "cancelled":
            raise asyncio.CancelledError()
        if self.fail == "failed":
            return SyncResult(
                outcome="FAILED", serving_safety="UNSAFE_TO_SERVE", blocked_code="OFFLINE"
            )
        return SyncResult(
            outcome="SUCCESS", serving_safety="SAFE_TO_SERVE", checked_documents=5
        )


@asynccontextmanager
async def context(start=True):
    host = Host()
    cfg = ServerConfig(max_retained_operations=1)
    r = MaintenanceOperationRegistry(coordinator=host, server_config=cfg)
    h = ApplicationServerService(
        coordinator=host,
        runtime_config=sample_runtime_config(),
        server_config=cfg,
        operations=r,
    )
    task = asyncio.create_task(r.start_operation(OperationKind.SYNC))
    try:
        await asyncio.wait_for(host.running.wait(), 1)
        key = r.active_operation_id
        if start:
            host.proceed.set()
            assert (await asyncio.wait_for(task, 1)).operation_id == key
        yield host, r, h, key, task
    finally:
        host.proceed.set()
        host.release.set()
        await asyncio.gather(task, return_exceptions=True)
        await r.wait_active(timeout=1)


async def quorum(r, n):
    async def ready():
        while r.waiter_count != n:
            await asyncio.sleep(0)

    await asyncio.wait_for(ready(), 0.75)


async def test_cancel_observer():
    async with context() as (host, r, _, k, _task):
        observer = asyncio.create_task(r.wait_active())
        await asyncio.sleep(0)
        observer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await observer
        assert (await r.get_operation(k)).status == Status.RUNNING
        host.release.set()
        assert await r.wait_active(timeout=1)


@pytest.mark.parametrize("value", [True, False, -0.01, float("inf"), float("nan"), "1"])
async def test_invalid(value):
    async with context() as (_, r, _, k, _task):
        with pytest.raises(ValueError):
            await r.wait_operation("missing", timeout=value)


@pytest.mark.parametrize("failure", [None, "after", "cancelled", "failed"])
async def test_many(failure):
    async with context() as (host, r, h, k, _task):
        host.fail = failure
        assert (await h.wait_operation(k, timeout=0)).status == Status.RUNNING
        assert r.waiter_count == 0
        tasks = [asyncio.create_task(s.wait_operation(k)) for s in (r, h, r)]
        try:
            await quorum(r, 3)
            tasks[0].cancel()
            with pytest.raises(asyncio.CancelledError):
                await tasks[0]
            assert r.waiter_count == 2
            assert (
                await asyncio.wait_for(r.wait_operation(k, timeout=0.01), 1)
            ).status == Status.RUNNING
            assert r.waiter_count == 2 and r.active_operation_id == k
            host.release.set()
            a, b = await asyncio.wait_for(asyncio.gather(*tasks[1:]), 1)
            assert a == b == await r.get_operation(k)
            assert a.status == (Status.SUCCEEDED if failure is None else Status.FAILED)
            assert a.finished_at and r.waiter_count == 0
            assert await r.wait_operation(k, timeout=0) == a
            assert await r.wait_active(timeout=1)
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.parametrize("rollback", [False, True])
async def test_reserved(rollback):
    async with context(False) as (host, r, _, k, starter):
        assert (await r.wait_operation(k, timeout=0)).status == Status.STARTING
        watcher = asyncio.create_task(r.wait_operation(k))
        try:
            await quorum(r, 1)
            host.fail = "before" if rollback else None
            host.proceed.set()
            if rollback:
                with pytest.raises(ServerHttpError):
                    await starter
                with pytest.raises(ServerHttpError) as exc:
                    await asyncio.wait_for(watcher, 0.6)
                assert exc.value.code == TransportErrorCode.OPERATION_NOT_FOUND
            else:
                await asyncio.wait_for(starter, 1)
                assert not watcher.done()
                host.release.set()
                assert (await asyncio.wait_for(watcher, 1)).status == Status.SUCCEEDED
            assert r.waiter_count == 0
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)


async def test_eviction():
    async with context() as (host, r, h, k, _starter):
        host.release.set()
        assert await r.wait_active(timeout=1)
        assert (await asyncio.wait_for(h.wait_operation(k), 1)).summary.checked_documents == 5
        host.release.clear()
        next_receipt = await r.start_operation(OperationKind.SYNC)
        assert r.retained_count() == 1
        with pytest.raises(ServerHttpError) as exc:
            await r.wait_operation(k, timeout=0)
        assert exc.value.code == TransportErrorCode.OPERATION_NOT_FOUND
        assert (
            await r.wait_operation(next_receipt.operation_id, timeout=0)
        ).status == Status.RUNNING


async def test_waiter_outlives_retention():
    async with context() as (host, r, h, key, starter):
        listener = asyncio.create_task(h.wait_operation(key))
        await quorum(r, 1)
        host.release.set()

        # Finish the old worker, then start its successor in the same loop turn.
        async def successor():
            while r.active_operation_id == key:
                await asyncio.sleep(0)
            return await r.start_operation(OperationKind.SYNC)

        next_receipt = await asyncio.wait_for(asyncio.create_task(successor()), 1)
        result = await asyncio.wait_for(listener, 1)
        assert result.status == Status.SUCCEEDED and result.operation_id == key
        assert next_receipt.operation_id != key and r.retained_count() == 1
        with pytest.raises(ServerHttpError) as exc:
            await r.wait_operation(key, timeout=0)
        assert exc.value.code == TransportErrorCode.OPERATION_NOT_FOUND
