"""Batch identity, completion order and resource bounds, using real sync contracts."""

import asyncio
from dataclasses import replace

import pytest
from atlasrag.domain.errors import DependencyUnavailableError
from atlasrag.domain.ingestion.source import derive_document_id
from atlasrag.services.sync.execution import BuildExecutionService
from atlasrag.services.sync.models import (
    BuildMode,
    BuildOutcome,
    ReconciliationResult,
    RecoveryTarget,
    ResidueCleanup,
)
from atlasrag.services.sync.planner import SyncPlanner
from stage5.helpers import PIPELINE, database, entry, scan
from stage5.test_execution import Recovery, Result, execute

pytestmark = pytest.mark.asyncio


def fixture(root, n):
    s = scan(*(entry(root, f"d{i:02}.txt", str(i)) for i in range(n)))
    plan = SyncPlanner().plan(s, database(), pipeline_fingerprint=PIPELINE)
    return plan, s, ReconciliationResult(outcome="CLEAN")


def target(a, pipeline=PIPELINE):
    return RecoveryTarget(
        document_id=a.document_id,
        revision_id=a.revision_id,
        content_hash=a.content_hash,
        relative_source_path=a.relative_source_path,
        pipeline_fingerprint=pipeline,
        boundary="CHUNKED",
    )


def ok(source, rev):
    return Result(
        document_id=derive_document_id(source.relative_source_path),
        revision_id=rev,
        outcome="READY",
    )


@pytest.mark.parametrize(
    "kind", ["missing", "content", "extra_recovery", "blocked", "old_pipeline", "forged"]
)
async def test_preflight(kind, tmp_path):
    p, s, c = fixture(tmp_path, 3)
    r = Recovery()
    calls = []

    async def full(source, fp, rev):
        calls.append(source)
        return ok(source, rev)

    if kind == "missing":
        s = scan(*s.entries[:2])
    if kind == "content":
        s = scan(*s.entries[:2], entry(tmp_path, "d02.txt", "modified"))
    if kind == "extra_recovery":
        c = ReconciliationResult(outcome="REPAIRED", recovery_targets=(target(p.builds[-1]),))
        p = p.model_copy(update={"actions": p.actions[:-1]})
    if kind == "blocked":
        c = ReconciliationResult(outcome="BLOCKED", blocked_reasons=("CONFLICT",))
    if kind == "old_pipeline":
        prior = SyncPlanner().plan(s, database(), pipeline_fingerprint="b" * 64)
        c = ReconciliationResult(
            outcome="REPAIRED", recovery_targets=(target(prior.builds[-1], "b" * 64),)
        )
    if kind == "forged":
        p = p.model_copy(update={"actions": tuple(reversed(p.actions))})
    with pytest.raises(ValueError):
        await BuildExecutionService(full_build=full, recovery=r, max_concurrency=2).execute(
            p, s, c
        )
    assert not calls and not r.resets and not r.resumed and not r.cleaned


@pytest.mark.parametrize("field", ["document_id", "revision_id"])
async def test_receipt(field, tmp_path):
    p, s, c = fixture(tmp_path, 1)
    r = Recovery()
    cleaned = []

    async def cleanup(doc):
        cleaned.append(doc)
        return True

    r.cleanup_non_current = cleanup

    async def full(source, fp, rev):
        return replace(
            ok(source, rev),
            **{
                field: derive_document_id("unrelated.txt")
                if field == "document_id"
                else "rev_" + "a" * 64
            },
        )

    with pytest.raises(ValueError):
        await BuildExecutionService(full_build=full, recovery=r, max_concurrency=1).execute(
            p, s, c
        )
    assert not cleaned and not r.cleaned


async def test_recovery_technical(tmp_path):
    async def never(*args):
        raise AssertionError

    r = Recovery()
    r.fail = DependencyUnavailableError()
    r.cleanup_result = False
    result, _ = await execute(tmp_path, full=never, recovery=r, with_recovery=True)
    (item,) = result.items
    assert (
        item.mode == BuildMode.RESUME_CHUNKED and item.outcome == BuildOutcome.TECHNICAL_FAILURE
    )
    assert (
        item.technical_code == "DEPENDENCY_UNAVAILABLE"
        and item.residue_cleanup == ResidueCleanup.FAILED
    )
    assert r.cleaned == [(item.document_id, item.revision_id)]


async def test_live_bound(tmp_path):
    args = fixture(tmp_path, 64)
    origin = set(asyncio.all_tasks())
    gate = asyncio.Event()
    started = asyncio.Event()
    calls = []

    async def full(source, fp, rev):
        calls.append(source.relative_source_path)
        if len(calls) == 2:
            started.set()
        await gate.wait()
        return ok(source, rev)

    service = BuildExecutionService(full_build=full, recovery=Recovery(), max_concurrency=2)
    task = asyncio.create_task(service.execute(*args))
    try:
        await asyncio.wait_for(started.wait(), 2)
        assert len(asyncio.all_tasks() - origin - {task}) < 24 and len(calls) == 2
    finally:
        gate.set()
        summary = await asyncio.wait_for(task, 2)
    assert len(summary.ready) == 64


async def test_cancel(tmp_path):
    args = fixture(tmp_path, 7)
    active = asyncio.Event()
    exited = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def full(source, fp, rev):
        calls.append(rev)
        active.set()
        try:
            await asyncio.Event().wait()
        finally:
            exited.set()
            await release.wait()

    svc = BuildExecutionService(full_build=full, recovery=Recovery(), max_concurrency=1)
    task = asyncio.create_task(svc.execute(*args))
    await asyncio.wait_for(active.wait(), 1)
    task.cancel()
    try:
        await asyncio.wait_for(exited.wait(), 1)
        assert not task.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
    assert len(calls) == 1


async def test_independent(tmp_path):
    args = fixture(tmp_path, 5)
    ran = []

    async def full(source, fp, rev):
        name = source.relative_source_path
        ran.append(name)
        if name.endswith("00.txt"):
            await asyncio.sleep(0)
            raise LookupError(name)
        if name.endswith("01.txt"):
            raise TypeError(name)
        return ok(source, rev)

    svc = BuildExecutionService(full_build=full, recovery=Recovery(), max_concurrency=2)
    with pytest.raises(LookupError, match="d00"):
        await svc.execute(*args)
    assert len(set(ran)) == 5


async def test_global_limit(tmp_path):
    args = fixture(tmp_path, 1)
    other = fixture(tmp_path / "other", 1)
    entered = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def full(source, fp, rev):
        calls.append(rev)
        entered.set()
        await release.wait()
        return ok(source, rev)

    svc = BuildExecutionService(full_build=full, recovery=Recovery(), max_concurrency=1)
    a = asyncio.create_task(svc.execute(*args))
    await asyncio.wait_for(entered.wait(), 1)
    b = asyncio.create_task(svc.execute(*other))
    try:
        for _ in range(12):
            await asyncio.sleep(0)
        assert calls == [args[0].builds[0].revision_id]
    finally:
        release.set()
        await asyncio.wait_for(asyncio.gather(a, b), 2)
    assert len(calls) == 2
