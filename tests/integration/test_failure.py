"""Real PG, real temporary Git. Only failure timing is injected."""

from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from cairn.changes import receipt_path
from cairn.errors import CairnError
from cairn.service import MemoryService

from .support import create, request


@pytest.mark.parametrize(
    "point", ["before_ref", "after_ref", "before_pg_commit", "after_pg_commit"]
)
def test_cut_and_replay(service, point):
    req = create(service, kind="IMPLEMENTATION_FACT")
    base = service.repair()

    def interrupt(location):
        if location == point:
            raise InterruptedError

    crashing = MemoryService(service.bound, fault=interrupt)
    with pytest.raises(InterruptedError):
        crashing.capture(req)
    head = service.store.head()
    if point == "before_ref":
        assert head == base
        with pytest.raises(CairnError, match="NOT_FOUND"):
            service.change_get("c1")
    else:
        assert head != base
        receipt = service.change_get("c1")
        assert receipt.memory_revision == head
        assert receipt.projection_status == (
            "READY" if point == "after_pg_commit" else "PENDING"
        )
    result = service.capture(req)
    assert result.projection_status == "READY" and len(result.accepted_ids) == 1
    if point != "before_ref":
        assert result.receipt_id == receipt.receipt_id and result.memory_revision == head
    assert service.capture(req) == result
    assert len(service.read().view.records) == 1
    assert (
        b"memory_revision" not in service.store.read(result.memory_revision)[receipt_path("c1")]
    )
    for _ in range(2):
        assert service.repair() == result.memory_revision
    with service.db.connection() as conn:
        assert conn.execute(
            "SELECT count(*) FROM cairn_v1.outbox WHERE store_id=%s AND revision=%s",
            (service.db.store_id, result.memory_revision),
        ).fetchone() == (1,)
        assert conn.execute(
            "SELECT count(*) FROM cairn_v1.receipts WHERE store_id=%s", (service.db.store_id,)
        ).fetchone() == (1,)


def test_postgres_failure_returns_committed_pending(service):
    def fail(point):
        if point == "before_pg_commit":
            raise psycopg.OperationalError("simulated")

    writer = MemoryService(service.bound, fault=fail)
    req = request(service, noop_reason="format")
    result = writer.capture(req)
    assert result.durability == "COMMITTED" and result.projection_status == "PENDING"
    assert result == service.change_get("c1")
    no_db = MemoryService(service.bound, dsn="")
    assert no_db.change_get("c1").receipt_id == result.receipt_id
    assert no_db.capture(req) == result
    with pytest.raises(CairnError, match="IDEMPOTENCY_KEY_REUSED"):
        no_db.capture(req.model_copy(update={"summary": "different"}))
    with pytest.raises(CairnError, match="MEMORY_NOT_READY"):
        no_db.capture(request(service, "c2", noop_reason="no semantic effect"))
    assert service.store.head() == result.memory_revision
    assert service.capture(req).projection_status == "READY"


def test_concurrent_same_request_and_stale_different_request(service):
    req = create(service, kind="IMPLEMENTATION_FACT")
    stale = request(service, "next", noop_reason="format")
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: MemoryService(service.bound).capture(req), range(3)))
    assert len(set(results)) == 1 and len(service.read().view.records) == 1
    with pytest.raises(CairnError, match="REVISION_CONFLICT"):
        service.capture(stale)


def test_projection_corruption_must_not_serve_old_rules(service):
    service.capture(create(service, kind="IMPLEMENTATION_FACT"))
    with service.db.connection() as conn:
        conn.execute("DELETE FROM cairn_v1.records WHERE store_id=%s", (service.db.store_id,))
    with pytest.raises(CairnError, match="MEMORY_NOT_READY"):
        service.read()
    service.repair()
    assert len(service.read().view.records) == 1


def test_true_process_crash_and_multi_process_replay(service, tmp_path):
    import json
    import subprocess
    import sys

    req = create(service, kind="IMPLEMENTATION_FACT")
    code = """
import os,sys
from pathlib import Path
from cairn.binding import load
from cairn.changes import ChangeRequest
from cairn.service import MemoryService
def stop(point):
    if point=="after_ref":
        os._exit(72)
MemoryService(load(Path(sys.argv[1])),fault=stop).capture(ChangeRequest.model_validate_json(sys.stdin.read()))
"""
    process = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path / "cfg")],
        input=req.model_dump_json(),
        text=True,
    )
    assert process.returncode == 72
    pending = service.change_get(req.idempotency_key)
    assert pending.projection_status == "PENDING"
    command = [
        sys.executable,
        "-m",
        "cairn.cli",
        "--config",
        str(tmp_path / "cfg"),
        "capture",
        "-",
    ]

    def replay():
        return json.loads(
            subprocess.check_output(command, input=req.model_dump_json(), text=True)
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(replay) for _ in range(2)]
        results = [f.result(timeout=30) for f in futures]
    assert results[0] == results[1] and results[0]["receipt_id"] == pending.receipt_id
    assert service.store.head() == pending.memory_revision
    assert len(service.read().view.records) == 1
