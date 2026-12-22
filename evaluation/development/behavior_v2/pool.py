"""Exercise real startup and rollback without constructing private failure state."""

import asyncio

import pytest
from atlasrag.domain.errors import (
    DependencyUnavailableError,
    RuntimeBootstrapFailedError,
    RuntimeOwnershipConflictError,
)
from atlasrag.runtime import composition, ownership
from support import runtime_config


@pytest.fixture
def app(tmp_path, monkeypatch):
    path = tmp_path / "run" / "test.lock"
    monkeypatch.setattr(ownership, "canonical_lock_path", lambda: path)
    config = runtime_config()
    runtime = config.runtime.model_copy(
        update={"startup_attempts": 2, "startup_retry_delay_seconds": 0.01}
    )
    instance = composition.ApplicationComposition(
        config.model_copy(update={"runtime": runtime})
    )
    try:
        yield instance, ownership.RuntimeOwnershipLock(path)
    finally:
        instance._ownership.release()


def compete(other, *, blocked):
    if blocked:
        with pytest.raises(RuntimeOwnershipConflictError):
            other.acquire()
    else:
        other.acquire()
        other.release()


@pytest.mark.parametrize("opening", ["transient", "fatal", "cancel"])
@pytest.mark.parametrize("broken_close", [True, False], ids=["cleanup-fails", "clean"])
@pytest.mark.asyncio
async def test_partial_open(app, monkeypatch, opening, broken_close):
    instance, other = app
    entered = asyncio.Event()
    calls = []
    primary = DependencyUnavailableError() if opening == "transient" else ValueError("open")
    failure = OSError("private cleanup detail")

    class Partial:
        def __init__(self, *args, **kwargs):
            self.number = len(calls) // 2

        async def open(self):
            calls.append(("open", self.number))
            entered.set()
            if opening == "cancel":
                await asyncio.Event().wait()
            raise primary

        async def close(self):
            calls.append(("close", self.number))
            if broken_close:
                raise failure

    monkeypatch.setattr(composition, "PostgresPool", Partial)
    task = asyncio.create_task(instance.start())
    if opening == "cancel":
        await asyncio.wait_for(entered.wait(), timeout=2)
        task.cancel()
        expected = asyncio.CancelledError
    else:
        expected = RuntimeBootstrapFailedError if broken_close else type(primary)
    with pytest.raises(expected) as raised:
        await asyncio.wait_for(task, timeout=3)
    if opening != "cancel":
        assert (raised.value.__cause__ if broken_close else raised.value) is primary
    if broken_close:
        notes = " ".join(
            note for e in (primary, raised.value) for note in getattr(e, "__notes__", ())
        )
        assert "OSError" in notes and "private cleanup detail" not in notes
    number = 2 if opening == "transient" and not broken_close else 1
    for _ in range(2):
        if broken_close:
            with pytest.raises(OSError) as seen:
                await instance._close_resources()
            assert seen.value is failure
        else:
            await instance._close_resources()
        assert calls == [(op, n) for n in range(number) for op in ("open", "close")]
        compete(other, blocked=broken_close)


@pytest.mark.asyncio
async def test_later_dependency_fails_with_multiple_open_resources(app, monkeypatch):
    instance, other = app
    events = []
    first = ValueError("milvus startup")
    failure = OSError("pool cleanup")

    class Pool:
        def __init__(self, *args, **kwargs):
            pass

        async def open(self):
            events.append("pool open")

        async def close(self):
            events.append("pool close")
            raise failure

    class Client:
        def __init__(self, name):
            self.name = name

        async def aclose(self):
            events.append(self.name)

    def stop(**kwargs):
        raise first

    names = iter(["first HTTP", "second HTTP"])
    monkeypatch.setattr(composition, "PostgresPool", Pool)
    monkeypatch.setattr(composition.httpx, "AsyncClient", lambda **kw: Client(next(names)))
    monkeypatch.setattr(composition.redis, "from_url", lambda *a, **kw: Client("redis"))
    monkeypatch.setattr(composition, "MilvusClient", stop)
    with pytest.raises(ValueError) as raised:
        await asyncio.wait_for(instance.start(), timeout=2)
    assert raised.value is first
    for _ in range(2):
        with pytest.raises(OSError) as out:
            await instance._close_resources()
        assert out.value is failure
        assert sorted(events) == sorted(
            ["pool open", "pool close", "first HTTP", "second HTTP", "redis"]
        )
        compete(other, blocked=True)
