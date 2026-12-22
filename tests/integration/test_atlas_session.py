"""Real interpreter, private descriptor passing and lifecycle. No database or model."""

import json
import os
import socket
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from cairn import atlas_session, atlas_worker
from cairn.errors import CairnError
from cairn.safety import canonical

# Replace only the PG/GPU operation in the real worker loop.
STUB = """
import os, socket, sys, time
sys.path.insert(0, sys.argv[1])
from cairn import atlas_worker as worker

def operation(request, *, reused, persistent):
    assert persistent
    query = request["query"]
    if spec := request.get("rerank"):
        with socket.fromfd(spec["fd"], socket.AF_UNIX, socket.SOCK_SEQPACKET) as channel:
            channel.sendall(query.encode())
            assert channel.recv(1024) == b"ack"
    if query == "fail":
        raise ValueError("no response")
    if query == "hang":
        time.sleep(10)
    return {"pid": os.getpid(), "query": query, "reused": reused}

worker._execute = operation
with socket.socket(fileno=int(sys.argv[-1])) as control:
    worker._session(control)
"""
COMMAND = [sys.executable, "-I", "-B", "-c", STUB, str(Path(atlas_worker.__file__).parents[1])]


@pytest.fixture
def session():
    instance = atlas_session.WorkerSession()
    try:
        yield instance
    finally:
        instance.close()


def send(session, query, *, env=None, channel=None, action="retrieve"):
    data = dict(action=action, query=query)
    fds = ()
    if channel:
        data["rerank"] = {"fd": -1}  # the remote descriptor must come from this call
        fds = (channel.fileno(),)
    return session.request(COMMAND, Path.cwd(), env or {}, canonical(data), fds)


def test_private_process_reuses_imports_and_recycles_on_config_and_count(session, monkeypatch):
    monkeypatch.setattr(atlas_session, "MAX_CALLS", 2)
    assert session._process is None
    first = send(session, "first")
    second = send(session, "second")
    assert not first["reused"] and second["reused"] and first["pid"] == second["pid"]
    assert second["query"] == "second"
    previous = session._process
    assert not send(session, "rotate")["reused"] and previous.poll() is not None
    assert not send(session, "new collection", env={"CAIRN_MILVUS_COLLECTION": "cairn_test"})[
        "reused"
    ]
    last = session._process
    session.close()
    assert last.poll() is not None
    with pytest.raises(CairnError, match="INDEX_UNAVAILABLE"):
        send(session, "closed")


def test_per_request_gateway_is_closed_and_concurrent_call_has_no_channel(session):
    with ThreadPoolExecutor(max_workers=1) as pool:
        for query in ("order", "reorder"):
            left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            with left, right:
                left.settimeout(5)
                future = pool.submit(send, session, query, channel=right)
                assert left.recv(100) == query.encode()
                right.close()
                with pytest.raises(CairnError, match="INDEX_UNAVAILABLE"):
                    send(session, "concurrent")
                left.sendall(b"ack")
                assert future.result(timeout=5)["query"] == query
                assert left.recv(1) == b""
            assert send(session, "no gateway")["reused"]


def test_failed_dispatch_has_no_replay_and_new_call_recovers(session):
    with ThreadPoolExecutor(max_workers=1) as pool:
        left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with left, right:
            left.settimeout(5)
            failed = pool.submit(send, session, "fail", channel=right)
            assert left.recv(100) == b"fail"
            left.sendall(b"ack")
            with pytest.raises(json.JSONDecodeError):
                failed.result(timeout=5)
            right.close()
            assert left.recv(1) == b""
    assert session._process is None and not send(session, "again")["reused"]
    with pytest.raises(json.JSONDecodeError):
        send(session, "not permitted", action="build")
    assert session._process is None


def test_idle_worker_is_reaped_and_large_exchange_is_bounded(session, monkeypatch):
    monkeypatch.setattr(atlas_session, "IDLE_SECONDS", 0.2)
    value = "x" * 400000
    assert send(session, value)["query"] == value
    process = session._process
    assert process.wait(timeout=4) == 0
    assert not send(session, "restart")["reused"]
    monkeypatch.setattr(atlas_session, "MAX_REPLY", 100)
    with pytest.raises(CairnError, match="INDEX_UNAVAILABLE"):
        send(session, "a" * 300)
    assert session._process is None


def test_timeout_drops_child_and_closes_descriptors(session, monkeypatch):
    before = len(os.listdir("/proc/self/fd"))
    send(session, "start")
    previous = session._process
    monkeypatch.setattr(atlas_session, "TIMEOUT", 0.05)
    with pytest.raises(TimeoutError):
        send(session, "hang")
    assert previous.poll() is not None and session._process is None
    assert len(os.listdir("/proc/self/fd")) <= before


def test_query_is_admitted_while_old_interpreter_is_still_exiting(session, monkeypatch):
    monkeypatch.setattr(atlas_session, "IDLE_SECONDS", 0.2)
    detached, release = threading.Event(), threading.Event()
    reap = session._reap

    def slow_reap(process):
        if process is not None and not detached.is_set():
            detached.set()
            release.wait(timeout=6)
        reap(process)

    monkeypatch.setattr(session, "_reap", slow_reap)
    before = send(session, "before")
    timer = session._timer
    try:
        assert detached.wait(timeout=4)
        assert session._process is None
        monkeypatch.setattr(atlas_session, "IDLE_SECONDS", 60)
        after = send(session, "during reap")
        assert not after["reused"] and after["pid"] != before["pid"]
        replacement = session._process
    finally:
        release.set()
        timer.join(timeout=4)
    assert not timer.is_alive() and session._process is replacement
    assert send(session, "after")["reused"]
