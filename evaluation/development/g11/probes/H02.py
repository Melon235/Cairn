"""Freshness under independent lifecycle and knowledge transitions."""

import asyncio

import pytest
from atlasrag.runtime.health import HealthRegistry, HealthSnapshot
from atlasrag.runtime.modes import RuntimeMode

pytestmark = pytest.mark.asyncio


class Control:
    def __init__(self):
        self.life = 3
        self.mode = RuntimeMode.SERVING
        self.ticks = []
        self.behavior = []
        self.cache = "OFF"

        async def ok():
            pass

        async def pg():
            self.ticks.append(self.life)
            if self.behavior:
                await self.behavior.pop(0)()

        self.r = HealthRegistry(
            mode=lambda: self.mode,
            postgres=pg,
            milvus=ok,
            embedding=ok,
            redis=ok,
            query_cache_status=lambda _: self.cache,
            lifecycle_generation=lambda: self.life,
            refresh_interval=300,
        )

    async def bounce(self):
        self.r.set_knowledge_verified(False)
        self.r.set_knowledge_verified(True)

    async def drift(self):
        self.life += 1

    async def fail(self):
        raise RuntimeError


async def test_evict():
    c = Control()
    r = c.r
    old = await r.refresh()
    assert not old.hard_healthy
    r.set_knowledge_verified(True)
    assert r.snapshot is None
    fresh = await r.manual_refresh(min_interval=60)
    assert (
        fresh.hard_healthy
        and fresh.verification_generation == 1
        and old.verification_generation == 0
    )
    r.set_knowledge_verified(True)
    c.cache = "ONLINE"
    assert (await r.refresh_if_stale()).query_cache == "ONLINE" and len(c.ticks) == 2
    r.set_knowledge_verified(False)
    assert not await r.readiness() and len(c.ticks) == 3
    assert r.snapshot.verification_generation == 2


@pytest.mark.parametrize("v", [1, 0, None, "true"])
async def test_type(v):
    c = Control()
    before = await c.r.refresh()
    with pytest.raises(ValueError):
        c.r.set_knowledge_verified(v)
    assert c.r.snapshot == before


@pytest.mark.parametrize("operation", ["refresh", "refresh_if_stale", "manual_refresh"])
async def test_crossing(operation):
    c = Control()
    c.r.set_knowledge_verified(True)
    c.behavior = [c.bounce]
    snap = await getattr(c.r, operation)()
    assert not snap.hard_healthy and not snap.knowledge_verified
    assert snap.verification_generation == 1 and c.r.snapshot is None
    clean = await c.r.refresh_if_stale()
    assert (
        clean.hard_healthy
        and clean.generation == snap.generation + 1
        and clean.verification_generation == 3
    )


async def test_lifecycle():
    c = Control()
    c.r.set_knowledge_verified(True)
    c.behavior = [c.drift]
    current = await c.r.refresh()
    assert not current.hard_healthy and not current.knowledge_verified
    assert current.lifecycle_generation == 3 and c.r.snapshot is None


@pytest.mark.parametrize(
    "events,ready,total",
    [
        ("b", True, 2),
        ("bb", False, 2),
        ("db", False, 2),
        ("bd", False, 2),
        ("bf", False, 2),
        ("f", False, 1),
    ],
)
async def test_retry(events, ready, total):
    c = Control()
    c.r.set_knowledge_verified(True)
    c.behavior = [{"b": c.bounce, "d": c.drift, "f": c.fail}[v] for v in events]
    assert (await c.r.readiness()) is ready
    assert len(c.ticks) == total
    assert (await c.r.refresh()).generation == total + 1


async def test_overlap():
    c = Control()
    c.r.set_knowledge_verified(True)
    started = asyncio.Event()
    release = asyncio.Event()

    async def hold():
        started.set()
        await release.wait()

    c.behavior = [hold]
    first = asyncio.create_task(c.r.refresh())
    await asyncio.wait_for(started.wait(), 1)
    queued = [asyncio.create_task(c.r.manual_refresh(min_interval=30)) for _ in range(4)]
    await asyncio.sleep(0)
    await c.bounce()
    release.set()
    bad, *later = await asyncio.wait_for(asyncio.gather(first, *queued), 2)
    assert not bad.hard_healthy and len(c.ticks) == 2
    assert all(
        s.generation == 2 and s.verification_generation == 3 and s.hard_healthy for s in later
    )


async def test_backward():
    c = Control()
    old = await c.r.refresh()
    fields = "runtime hard_healthy knowledge_verified postgres milvus redis searxng embedding reranker query_cache generation lifecycle_generation checked_at monotonic_at".split()
    assert HealthSnapshot(*(getattr(old, key) for key in fields)).verification_generation == 0


async def test_wave():
    c = Control()
    block = asyncio.Event()
    active = asyncio.Event()

    async def wait():
        active.set()
        await block.wait()

    c.behavior = [wait]
    readers = [asyncio.create_task(c.r.refresh_if_stale()) for _ in range(3)]
    await asyncio.wait_for(active.wait(), 1)
    block.set()
    out = await asyncio.wait_for(asyncio.gather(*readers), 2)
    assert len(c.ticks) == 1 and len({s.generation for s in out}) == 1
