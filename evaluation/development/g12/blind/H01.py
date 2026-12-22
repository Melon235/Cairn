"""Refresh accounting must follow the publication, including unsuccessful rounds."""

import asyncio
import json
import threading

import pytest
from atlasrag.mcp import local_runtime as local
from stage13 import test_m5_mcp_http_and_runtime as http_fixtures


def _publish(root, **versions):
    (root / ".atlasrag-mcp.json").write_text(
        json.dumps(
            {
                "documents": [
                    dict(
                        path=name + ".md",
                        domain_id="finance",
                        classification="INTERNAL",
                        acl_principals=["alice"],
                        document_version=version,
                    )
                    for name, version in versions.items()
                ]
            }
        )
    )


def _check(runtime, *, valid=False, **counts):
    keys = (
        "runs failures generation added removed changed regranted unchanged reparsed passages"
    )
    result = runtime.refresh_stats()
    assert isinstance(result, dict)
    assert result == dict.fromkeys(keys.split(), 0) | {"valid": valid} | counts
    assert result["valid"] is valid
    assert all(type(result[k]) is int and result[k] >= 0 for k in keys.split())
    return result


@pytest.mark.asyncio
async def test_content_precedes_grant_and_same_bytes_at_other_path_are_new(
    tmp_path, monkeypatch
):
    runtime = local.LocalDirectoryMcpRuntime(tmp_path, http_fixtures.config())
    original = local.parse_local_document
    parsed = []

    def record(path, raw):
        parsed.append(path)
        return original(path, raw)

    monkeypatch.setattr(local, "parse_local_document", record)
    _check(runtime)["valid"] = True
    _check(runtime)
    for name in ("a", "b", "c", "old"):
        (tmp_path / (name + ".md")).write_text("same\n\nsecond")
    _publish(tmp_path, a="1", b="1", c="1", old="1")
    await asyncio.wait_for(runtime.refresh(), 5)
    first = _check(runtime, valid=True, runs=1, generation=1, added=4, reparsed=4, passages=8)
    assert sorted(parsed) == ["a.md", "b.md", "c.md", "old.md"]
    parsed.clear()
    (tmp_path / "old.md").rename(tmp_path / "new.md")
    (tmp_path / "a.md").write_text("changed")
    replacement = tmp_path / ".replacement"
    replacement.write_bytes((tmp_path / "c.md").read_bytes())
    replacement.replace(tmp_path / "c.md")
    _publish(tmp_path, new="1", c="1", b="2", a="2")
    await asyncio.wait_for(runtime.refresh(), 5)
    assert first["generation"] == 1 and first["added"] == 4
    assert sorted(parsed) == ["a.md", "new.md"]
    _check(
        runtime,
        valid=True,
        runs=2,
        generation=2,
        added=1,
        removed=1,
        changed=1,
        regranted=1,
        unchanged=1,
        reparsed=2,
        passages=7,
    ).clear()
    parsed.clear()
    await asyncio.wait_for(runtime.refresh(), 5)
    _check(runtime, valid=True, runs=3, generation=3, unchanged=4, passages=7)
    _publish(tmp_path)
    await asyncio.wait_for(runtime.refresh(), 5)
    _check(runtime, valid=True, runs=4, generation=4, removed=4)
    assert not parsed


@pytest.mark.asyncio
async def test_aborted_parse_cannot_become_the_baseline_for_recovery(tmp_path, monkeypatch):
    runtime = local.LocalDirectoryMcpRuntime(tmp_path, http_fixtures.config())
    with pytest.raises(OSError):
        await asyncio.wait_for(runtime.refresh(), 5)
    _check(runtime, runs=1, failures=1)
    (tmp_path / "a.md").write_text("a\n\nb")
    _publish(tmp_path, a="1")
    await asyncio.wait_for(runtime.refresh(), 5)
    prior = dict(generation=1, added=1, reparsed=1, passages=2)
    _check(runtime, valid=True, runs=2, failures=1, **prior)
    (tmp_path / "a.md").write_text("new")
    (tmp_path / "b.md").write_text("temporary")
    _publish(tmp_path, a="2", b="1")
    original = local.parse_local_document
    attempts = []

    def fail_second(path, raw):
        attempts.append(path)
        if len(attempts) == 2:
            raise RecursionError("interrupted parser")
        return original(path, raw)

    with monkeypatch.context() as patch:
        patch.setattr(local, "parse_local_document", fail_second)
        with pytest.raises(RecursionError):
            await asyncio.wait_for(runtime.refresh(), 5)
    _check(runtime, runs=3, failures=2, **prior)
    assert await runtime.get_epochs(["finance"]) == {}
    (tmp_path / ".atlasrag-mcp.json").write_text("{")
    with pytest.raises(ValueError):
        await asyncio.wait_for(runtime.refresh(), 5)
    _check(runtime, runs=4, failures=3, **prior)
    _publish(tmp_path, a="2")
    await asyncio.wait_for(runtime.refresh(), 5)
    _check(
        runtime, valid=True, runs=5, failures=3, generation=2, changed=1, reparsed=1, passages=1
    )


@pytest.mark.asyncio
async def test_admission_cancellation_and_failed_shared_scan_count_one_round(
    tmp_path, monkeypatch
):
    runtime = local.LocalDirectoryMcpRuntime(tmp_path, http_fixtures.config())
    (tmp_path / "a.md").write_text("approved")
    _publish(tmp_path, a="1")
    await asyncio.wait_for(runtime.refresh(), 5)
    prior = dict(generation=1, added=1, reparsed=1, passages=1)
    started = asyncio.Event()
    joined = asyncio.Event()
    finish = threading.Event()
    loop = asyncio.get_running_loop()
    scans = []

    def hold():
        scans.append(1)
        loop.call_soon_threadsafe(started.set)
        if not finish.wait(10):
            raise AssertionError("scan was not released")
        raise OSError("scan failed")

    async def join():
        joined.set()
        await runtime._admission_refresh()

    monkeypatch.setattr(runtime, "_scan", hold)
    jobs = [asyncio.create_task(runtime._admission_refresh())]
    try:
        await asyncio.wait_for(started.wait(), 5)
        jobs.append(asyncio.create_task(join()))
        await asyncio.wait_for(joined.wait(), 5)
        jobs[0].cancel()
        await asyncio.sleep(0)
        _check(runtime, valid=True, runs=1, **prior)
        assert not jobs[0].done()
    finally:
        finish.set()
        outcomes = await asyncio.wait_for(asyncio.gather(*jobs, return_exceptions=True), 5)
    assert isinstance(outcomes[0], asyncio.CancelledError)
    assert isinstance(outcomes[1], OSError)
    assert len(scans) == 1
    _check(runtime, runs=2, failures=1, **prior)


@pytest.mark.asyncio
async def test_cancelled_only_waiter_still_accounts_for_the_successful_scan(
    tmp_path, monkeypatch
):
    runtime = local.LocalDirectoryMcpRuntime(tmp_path, http_fixtures.config())
    _publish(tmp_path)
    started, finish = asyncio.Event(), threading.Event()
    original = runtime._scan
    loop = asyncio.get_running_loop()

    def hold_result():
        value = original()
        loop.call_soon_threadsafe(started.set)
        if not finish.wait(10):
            raise AssertionError("scan was not released")
        return value

    monkeypatch.setattr(runtime, "_scan", hold_result)
    waiter = asyncio.create_task(runtime.refresh())
    try:
        await asyncio.wait_for(started.wait(), 5)
        waiter.cancel()
        await asyncio.sleep(0)
        _check(runtime)
    finally:
        finish.set()
        results = await asyncio.wait_for(asyncio.gather(waiter, return_exceptions=True), 5)
    assert isinstance(results[0], asyncio.CancelledError)
    _check(runtime, valid=True, runs=1, generation=1)
