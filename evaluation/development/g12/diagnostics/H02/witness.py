"""A fresh local lease must not enter between publication and gate closure."""

import asyncio

import pytest
from atlasrag.domain.errors import RuntimeShuttingDownError
from atlasrag.runtime.cache_freshness import CacheFreshnessState
from stage10.runtime_harness import build_harness, request


@pytest.mark.asyncio
async def test_lease_after_shutdown_has_started():
    h = build_harness()
    # The harness normally doesn't supply this state. Make a late admission
    # observable even when the access is fully functional.
    h.freshness.state = CacheFreshnessState.TRUSTED
    await h.start()
    started = asyncio.Event()

    async def close():
        started.set()
        await h.coordinator.shutdown()

    async with asyncio.timeout(5):
        h.retrieval.hold = True
        reader = asyncio.create_task(h.coordinator.run_query(request()))
        await h.retrieval.started.wait()
        initial_recoveries = h.freshness.recover_calls
        closing = asyncio.create_task(close())
        admitted = []
        try:
            # The close task runs up to its first actual suspension before we resume.
            await started.wait()
            try:
                async with h.coordinator.local_evidence_lease() as trusted:
                    admitted.append((trusted, h.gate.active_queries))
            except RuntimeShuttingDownError:
                pass
            assert h.gate.active_queries == 1
        finally:
            h.retrieval.release.set()
            await reader
            await closing
    assert h.retrieval.cancel_seen == 0 and h.log == ["close", "release"]
    assert not admitted
    assert h.freshness.recover_calls == initial_recoveries
    assert h.gate.active_queries == 0
