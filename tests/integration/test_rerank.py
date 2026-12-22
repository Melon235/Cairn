"""Real local socket boundary and PG, no external service."""

import os
import socket

import pytest

from cairn import rerank
from tests.unit.test_rerank import body, configure, route


@pytest.fixture
def grant(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    path = tmp_path / "rerank.env"
    configure(path)
    monkeypatch.setenv("CAIRN_RERANK_ENV", str(path))
    return path


def test_dispatch_channel_rejects_third_attempt(grant, monkeypatch):
    sent = []

    def post(policy, data):
        sent.append(1)
        return "OK", b'{"usage":{"prompt_tokens":30,"completion_tokens":8}}'

    monkeypatch.setattr(rerank, "_post", post)
    parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    with parent, child:
        for i in range(3):
            child.sendall(bytes([i]) + body())
        route().serve(parent)
        assert len(sent) == 2 and child.recv(128).startswith(b"\0OK ")
    assert not os.path.islink(route().grant.ledger)


@pytest.mark.parametrize("wire_error", ["TIMEOUT", "INVALID_OUTPUT"])
def test_public_reader_keeps_rrf_and_reports_degraded(service, monkeypatch, wire_error):
    from cairn import atlas
    from cairn.context import ContextRequest, QueryService
    from cairn.evidence import sync

    from .support import approve, create
    from .test_index import Adapter

    mock = Adapter()

    def invoke(payload, *, gateway=None):
        result = mock.invoke(payload)
        if payload["action"] == "retrieve":
            assert gateway and gateway.grant is None
            trace = dict(
                requested="LLM",
                actual="RRF",
                model="deepseek-flash",
                prompt_version="listwise-json-v1",
                runtime_fingerprint="f" * 64,
                candidate_digest="e" * 64,
                pool_size=1,
                covered=1,
                attempts=2,
                prompt_tokens=0,
                completion_tokens=0,
                missing_usage=2,
                elapsed_ms=3,
                reason=wire_error,
            )
            result.update(
                ordering="RRF", degraded=True, rerank_trace=trace, runtime_fingerprint="f" * 64
            )
            result["evidence"][0]["scores"] = {"rerank_score": None, "fusion_score": 0.03}
        return result

    monkeypatch.setenv("CAIRN_RERANK_ENV", "missing")
    monkeypatch.setattr(atlas, "invoke", invoke)
    monkeypatch.setattr(atlas, "backend", lambda: "f" * 64)
    monkeypatch.setattr(atlas, "configured", lambda: True)
    mid = approve(service, service.capture(create(service)))
    sync(service)
    pack = QueryService(service).context(
        ContextRequest(task="retry", phase="plan", token_budget=20000)
    )
    assert pack.rerank_trace.reason == wire_error and pack.rerank_trace.attempts == 2
    assert pack.degradation_reasons == ["RERANKER_DEGRADED"]
    doc = pack.supporting_documents[0]
    assert doc["memory_id"] == mid and doc["ordering"] == "RRF"
    assert doc["sources"] == pack.mandatory_constraints[0]["sources"]


def test_continuously_blocked_transport_returns_within_deadline(grant, monkeypatch):
    import sqlite3
    import time
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import closing

    configure(grant, TIMEOUT_SECONDS="1", MAX_HTTP_ATTEMPTS="1", MAX_REQUESTS="1")
    hold = grant.with_name("slow.py")
    hold.write_text("import sys,time\nsys.stdin.buffer.read()\ntime.sleep(20)\n")
    monkeypatch.setattr(rerank, "_HTTP_SCRIPT", hold)
    parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    gateway = route()
    start = time.monotonic()
    with parent, child, ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(gateway.serve, parent)
        child.settimeout(5)
        child.sendall(b"\0" + body())
        assert child.recv(128) == b"\0TIMEOUT"
        future.result(timeout=2)
    assert time.monotonic() - start < 6
    assert gateway.totals()["missing_usage"] == 1
    assert route().exchange(body()) == b"BUDGET"
    with closing(sqlite3.connect(gateway.grant.ledger)) as conn:
        assert conn.execute("select reserved,result from attempts").fetchone() == (
            rerank.RESERVE,
            "TIMEOUT",
        )
