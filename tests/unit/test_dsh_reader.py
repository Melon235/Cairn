"""Checks on dispatch, operator identity, pinned turns and CPU-only parking doubles."""

import asyncio
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from cairn import atlas_worker, dsh_reader
from cairn.atlas_session import MAX_CALLS, WorkerSession
from cairn.errors import CairnError
from cairn.safety import canonical


@pytest.mark.parametrize(
    "args", [["dsh-reader", "--socket", "/private/socket"], ["dsh-recall"]]
)
def test_manual_dsh_invocations_do_not_discover_local_models(args, monkeypatch):
    from cairn.cli import parser

    monkeypatch.setenv("CAIRN_ATLAS_ROOT", "/configured")
    assert parser().parse_args(args).retrieval == "lexical"


@pytest.fixture
def reader(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    service = SimpleNamespace(bound=SimpleNamespace(repo=repo))
    worker = WorkerSession(measure=True)
    monkeypatch.setattr(dsh_reader, "registration", lambda _: service.bound)

    def fake_recall(service, request, cwd, *, retrieval, session, host_json, cache):
        assert retrieval == "lexical" and host_json and session is worker
        if request.task == "unavailable":
            raise CairnError("INDEX_UNAVAILABLE")
        return {
            "memory": {
                "revision": "a" * 40,
                "snapshot": "b" * 64,
                "evidence": [{"id": request.task, "version": "c" * 64}],
                "wiki": [{"page_id": "page", "page_version": "d" * 64, "section_id": "about"}],
                "more": [{"id": "extra", "version": "e" * 64}],
            },
            "retrieval": {},
        }

    monkeypatch.setattr(dsh_reader, "recall", fake_recall)
    monkeypatch.setattr(
        dsh_reader, "read_detail", lambda s, q, p: dict(text=q.id, offset=q.offset)
    )
    with dsh_reader.closing(worker):
        yield dsh_reader.Reader(service, tmp_path / "config", "lexical", worker)


def send(reader, task="sample", **overrides):
    data = dict(
        protocol=1,
        cwd=str(reader.service.bound.repo),
        command="dsh-recall",
        retrieval="lexical",
        input=dict(task=task, details=True),
    )
    return reader.handle(canonical({**data, **overrides}))


def read(reader, turn, **pins):
    data = dict(revision="a" * 40, snapshot="b" * 64, id="sample", version="c" * 64)
    return send(reader, command="dsh-read", turn=turn, input={**data, **pins})["result"]


def test_existing_turn_address_only_and_page_offset(reader):
    first = send(reader)
    token = first["turn"]
    assert first["result"]["retrieval"]["reader"]["ordinal"] == 1
    with pytest.raises(CairnError, match="INDEX_UNAVAILABLE"):
        send(reader, "unavailable")
    second = send(reader, "different")
    assert second["result"]["retrieval"]["reader"]["ordinal"] == 3
    assert second["turn"] != token
    assert read(reader, token, offset=12) == {"text": "sample", "offset": 12}
    assert read(reader, token, id="extra", version="e" * 64)["text"] == "extra"
    assert (
        read(reader, token, id="page", version="d" * 64, section_id="about")["text"] == "page"
    )
    for override in [
        {"turn": None},
        {"turn": second["turn"]},
        {"version": "f" * 64},
        {"id": "arbitrary"},
        {"scope": {"paths": ["pkg"]}},
        {"revision": "a" * 39 + "0"},
        {"snapshot": "2" * 64},
        {"section_id": "about"},
        {"id": "page", "version": "d" * 64},
    ]:
        with pytest.raises(CairnError, match="SCOPE_DENIED"):
            read(reader, **{"turn": token, **override})
    assert "sample" not in repr(reader.turns)
    no_details = send(reader, input={"task": "sample", "details": False})
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        read(reader, no_details["turn"])
    for _ in range(MAX_CALLS):
        send(reader)
    assert len(reader.turns) == MAX_CALLS
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        read(reader, token)


def test_cross_workspace_policy_or_dispatch_cannot_downgrade(reader, monkeypatch):
    for data in [
        {"protocol": True},
        {"protocol": 2},
        {"command": "capture"},
        {"turn": "9" * 32},
        {"cwd": "/wrong"},
        {"retrieval": "auto"},
        {"retrieval": "atlas-required"},
        {"input": {"task": "a", "private": True}},
        {"config": "/wrong"},
    ]:
        with pytest.raises((CairnError, ValidationError)):
            send(reader, **data)
    with pytest.raises(CairnError, match="INVALID_REQUEST"):
        reader.handle(b"a" * (dsh_reader.MAX_BYTES + 1))
    with pytest.raises(CairnError, match="SECRET_DETECTED"):
        send(reader, "password=not-real")
    assert not reader.turns and not reader.ordinal
    monkeypatch.setattr(dsh_reader, "registration", lambda _: None)
    with pytest.raises(CairnError, match="PROJECT_NOT_BOUND"):
        send(reader)
    assert not reader.turns


@pytest.mark.parametrize("resident", [False, True])
def test_models_move_only_at_parking_boundaries(resident):
    events = []

    class Model:
        def __init__(self):
            self.device = "cuda:0"

        def to(self, device):
            self.device = device
            events.append(device)

        def parameters(self):
            return [self]

        def buffers(self):
            return [self]

    class Provider:
        def __init__(self, device):
            self._loaded = SimpleNamespace(
                identity=SimpleNamespace(device=device), model=Model()
            )

        async def initialize(self, allow_download):
            assert not allow_download
            events.append("load")

    cache = atlas_worker._Resident(object()) if resident else {}
    for key in ("embedding", "reranker"):
        provider, reused = asyncio.run(atlas_worker._activate(key, Provider, cache))
        assert not reused
        atlas_worker._park(key, provider, cache)
        again, reused = asyncio.run(atlas_worker._activate(key, Provider, cache))
        assert again is provider and reused and key not in cache
        atlas_worker._park(key, again, cache)
        assert cache[key]._loaded.model.device == ("cuda:0" if resident else "cpu")
    assert events == (["load"] if resident else ["load", "cpu", "cuda:0", "cpu"]) * 2
    other, reused = asyncio.run(atlas_worker._activate("reranker", Provider, None))
    assert not reused and other is not provider
    cache["reranker"]._loaded.identity.device = "wrong"
    with pytest.raises(ValueError):
        asyncio.run(atlas_worker._activate("reranker", Provider, cache))
    assert "reranker" not in cache


@pytest.mark.parametrize("idle", [-1, 61, True, "1", 0.5])
def test_gpu_residency_is_explicit_and_bounded(idle):
    with pytest.raises(CairnError, match="INVALID_REQUEST"):
        WorkerSession(gpu_idle_seconds=idle)
    with pytest.raises(CairnError, match="INVALID_REQUEST"):
        WorkerSession(gpu_idle_seconds=60, keep_models=True)
    session = WorkerSession(gpu_idle_seconds=1)
    assert session.measure and session.keep_models
    with pytest.raises(CairnError, match="INDEX_UNAVAILABLE"):
        session.request([], None, {}, b"", (1,))
    assert session._process is None
    session.close()
