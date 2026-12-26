"""Offline interruption tests. No credentials, production state, or remote clients."""

import io
import json
import os
import socket
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloud.codex.p15 import claim, gate, identity
from cloud.codex.p15b import registry
from cloud.codex.p15b.common import ROOT, read, receive
from cloud.codex.p16 import recovery, worker
from cloud.codex.p16.events import Trace, TracedGate, WorkerFailure
from cloud.codex.p16.history import History, proofs
from cloud.codex.p16.incident import verify_open
from cloud.codex.p16.recovery import Rehearsal
from evaluation.development.flash.construction.trial import host, ledger, tickets
from evaluation.development.flash.construction.trial.base import (
    baseline,
    digest,
    encode,
    tree_hash,
)
from tests.unit.test_yard_trial import sample

from .cloud03_controls import make_lease
from .dsh_transport import respond
from .dsh_yard_host_case import changes, script


@pytest.fixture(autouse=True)
def isolated():
    assert not identity.ROOT.exists() and not Path("/run/docker.sock").exists()
    assert {name for _, name in socket.if_nameindex()} == {"lo"}
    assert not {"DEEPSEEK_API_KEY", "HTTPS_PROXY", "CAIRN_DSN"} & os.environ.keys()


@pytest.fixture
def trial(tmp_path):
    trial = Rehearsal(tmp_path / "data", tmp_path / "witness", Ed25519PrivateKey.generate())
    trial.create()
    return trial


def reopen(trial):
    return Rehearsal(trial.root, trial.witness, trial.key)


def events(trial):
    return [
        json.loads(line) for line in (trial.root / "events.jsonl").read_bytes().splitlines()
    ]


def test_process_exit_after_dsh_before_grade(trial):
    # The parent retains the disposable test identity in memory, never on disk.
    pid = os.fork()
    if pid == 0:
        try:
            before = baseline()
            patch = {k: v for k, v in changes("quantity", 1).items() if before.get(k) != v}
            with script(ledger.SCHEDULE[0], patch, before) as (port, requests):
                trial.capture(port, worker.native)
            assert len(requests) == 5
        except Exception:
            os._exit(1)
        os._exit(71)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 71
    lease = trial.root / "leases/001.json"
    assert read(lease)["open"] and not (trial.root / "decisions/1").exists()
    with pytest.raises(ValueError, match="Outstanding"):
        reopen(trial).capture(1, worker.native)
    restored = reopen(trial).recover()
    assert restored.state["done"] == 1 and restored.state["spent"] == 184500
    assert all(restored.rows[0]["grade"]["gates"].values())
    assert len(restored.chains["quantity", "N"]) == 2
    assert len(restored.chains["quantity", "G"]) == 1
    snapshot = lease.read_bytes()
    assert reopen(trial).recover().state == restored.state
    assert lease.read_bytes() == snapshot
    completed = [ev["stage"] for ev in events(trial) if ev["outcome"] == "OK"]
    assert completed.count("hold") == completed.count("settled") == 5
    assert completed.count("grade") == completed.count("close") == 1
    assert completed.count("commit") == 1
    assert completed.index("checkpoint") < completed.index("grade")


def response(n, tool=False):
    sink = Mock(wfile=io.BytesIO())
    respond(sink, n, [("catalog", dict(query="demo"))] if tool else [])
    return 200, "text/event-stream", sink.wfile.getvalue()


def exchange(relay, n, *, invalid=False):
    prefix = "" if relay.arm == "N" else "Cairn project recall.\n"
    data = dict(
        model="deepseek-flash",
        thinking={"type": "disabled"},
        max_tokens=2048,
        stream=True,
        tools=[{"name": name} for name in relay.spec["tools"]],
        messages=[
            dict(role="user", content=[dict(type="text", text=prefix + relay.spec["prompt"])])
        ],
    )
    if invalid:
        data["thinking"]["type"] = "enabled"
    relay.exchange(n, digest(relay.grant), encode(data).encode())


def transcript(relay, chain, *, lost=False):
    raw = sample(relay.arm, relay.lease["previous_nusd"], lost=lost)
    raw.update(prior=tree_hash(chain[-1]), meter=relay.wire.copy(), elapsed_ms=1)
    if relay.arm != "N":
        raw["index"] = dict(files=1024, ms=1)
    raw["events"][0].update(relay.sent[0])
    if not lost:
        raw["events"][1].update(relay.replies[0])
    return chain[-1], raw


def one(relay, chain):
    exchange(relay, 1)
    return transcript(relay, chain)


def fake_grade(slot, before, patch, raw, trace):
    assert not patch
    return dict(
        before=tree_hash(before),
        after=tree_hash(before),
        edits=[],
        ci_ms=1,
        gates=dict(
            finished=False,
            scope=True,
            built=False,
            public=False,
            hidden=False,
            regression=False,
            mutation=False,
        ),
        mutation="absent",
    )


@pytest.fixture
def scripted(monkeypatch):
    calls = []

    def exchange_local(self, raw):
        calls.append(len(raw))
        return response(1)

    monkeypatch.setattr(gate.Loopback, "exchange", exchange_local)
    monkeypatch.setattr(worker, "grade", fake_grade)
    return calls


@pytest.mark.parametrize(
    "failure,code",
    [
        ("policy", "WIRE_POLICY"),
        ("ipc", "IPC_EOF"),
        ("meter", "METER_MISMATCH"),
        ("scope", "COLLECT_SCOPE"),
    ],
)
def test_four_indistinguishable_cuts_at_38(tmp_path, failure, code):
    # Synthetic slot, no copy of a paid lease, tree, prompt history or response.
    slot = ledger.SCHEDULE[37]
    assert ledger.name(slot) == "quantity-3-N"
    trace = Trace(tmp_path / "events", 38, 38)
    identity.exclusive(trace.path, b"")
    lease = make_lease(position=38, attempt=38, slot=ledger.name(slot))
    local = Mock(kind="loopback")
    local.exchange.side_effect = [response(n, True) for n in range(1, 11)]
    relay = TracedGate(
        tmp_path / "relay",
        Ed25519PrivateKey.generate(),
        lease,
        slot,
        tickets.prompt("quantity", 3),
        lease["contract"],
        local,
        trace=trace,
    )
    with pytest.raises((RuntimeError, ValueError)):
        for n in range(1, 11):
            exchange(relay, n)
        if failure == "policy":
            exchange(relay, 11, invalid=True)
        elif failure == "ipc":
            with trace.at("receive"):
                receive(io.BytesIO())
        elif failure == "scope":
            with trace.at("session"):
                tree = tmp_path / "work"
                tree.mkdir()
                (tree / "protected.txt").write_text("unauthorized")
                host.collect(tree, {}, {}, 3)
        else:
            with trace.at("reconcile", 10):
                raw = sample("N")
                raw["meter"] = []
                relay.reconcile(raw)
    assert local.exchange.call_count == 10
    assert set(proofs(relay.folder)) == {"grant"} | {
        f"{n}.{step}" for n in range(1, 11) for step in ("hold", "settled")
    }
    event = json.loads(trace.path.read_bytes().splitlines()[-1])
    assert event["reason"] == code and event["position"] == event["attempt"] == 38
    assert event["request"] == (11 if failure == "policy" else 10)


def test_grade_failure_and_crash_before_close(trial, scripted, monkeypatch):
    trial.capture(1, one)
    path = trial.root / "leases/001.json"
    initial = path.read_bytes()
    with monkeypatch.context() as ctx:
        ctx.setattr(worker, "grade", Mock(side_effect=WorkerFailure("IPC_EOF")))
        with pytest.raises(WorkerFailure):
            reopen(trial).recover()
    assert path.read_bytes() == initial
    assert any(e.get("reason") == "IPC_EOF" and e["stage"] == "grade" for e in events(trial))
    with monkeypatch.context() as ctx:
        ctx.setattr(recovery, "store", Mock(side_effect=OSError("private-canary")))
        with pytest.raises(OSError):
            reopen(trial).recover()
    assert path.read_bytes() == initial and (trial.root / "decisions/1").exists()
    monkeypatch.setattr(worker, "grade", Mock(side_effect=AssertionError("double grade")))
    result = reopen(trial).recover()
    assert result.state["done"] == 1 and len(scripted) == 1
    assert result.state == ledger.Journal(trial.root / "leases", "loopback").state
    assert b"private-canary" not in (trial.root / "events.jsonl").read_bytes()


def test_ten_settled_no_delivery_stays_frozen(trial, monkeypatch):
    local = Mock(side_effect=[response(i, True) for i in range(1, 11)])
    monkeypatch.setattr(gate.Loopback, "exchange", local)

    def interrupted(relay, chain):
        for n in range(1, 11):
            exchange(relay, n)
        receive(io.BytesIO())

    with pytest.raises(ValueError, match="IPC closed"):
        trial.capture(1, interrupted)
    original = read(trial.root / "leases/001.json")
    wire = proofs(trial.root / "relay/1")
    history = History(trial.record, "loopback")
    report = verify_open(history, original, wire)
    assert report["holds"] == report["tool_use"] == 10
    assert report["held_nusd"] == ledger.CAP and report["open_known_nusd"] > 0
    for operation in (reopen(trial).recover, lambda: reopen(trial).capture(1, one)):
        with pytest.raises(ValueError, match="No signed delivery"):
            operation()
    assert local.call_count == 10 and original == read(trial.root / "leases/001.json")
    assert any(e.get("reason") == "IPC_EOF" and e["request"] == 10 for e in events(trial))
    assert not list((trial.root / "decisions").iterdir())
    wire["10.settled"]["payload"]["usage"]["output_tokens"] += 1
    with pytest.raises(InvalidSignature):
        verify_open(history, original, wire)
    del wire["10.settled"]
    with pytest.raises(ValueError, match="Unmatched"):
        verify_open(history, original, wire)


def test_first_loss_preserves_cap_and_retry_across_reopen(trial, scripted, monkeypatch):
    def unanswered(relay, chain):
        with pytest.raises(gate.NoResponse):
            exchange(relay, 1)
        return transcript(relay, chain, lost=True)

    with monkeypatch.context() as ctx:
        ctx.setattr(gate.Loopback, "exchange", Mock(side_effect=gate.NoResponse))
        trial.capture(1, unanswered)
    first = reopen(trial).recover()
    assert first.state["retry"] and first.state["spent"] == ledger.CAP
    assert first.state["done"] == first.state["extras"] == 0
    assert len(first.chains["quantity", "N"]) == 1
    reopen(trial).capture(1, one)
    result = reopen(trial).recover()
    row = result.rows[1]
    assert result.state["done"] == result.state["extras"] == 1
    assert row["position"] == 1 and row["attempt"] == 2 and row["slot"].endswith("-retry")
    assert row["previous_nusd"] == ledger.CAP and row["prior"] == first.state["chain"]
    assert row["raw"]["meter"][0]["ceiling"] == 2 * ledger.CAP
    assert result.state["spent"] == ledger.CAP + row["bill"]["cost_nusd"]
    assert len(scripted) == 1 and not result.state["retry"]


def test_unknown_charge_is_never_a_retry(trial, monkeypatch):
    local = Mock(side_effect=TimeoutError("not a confirmed loss"))
    monkeypatch.setattr(gate.Loopback, "exchange", local)
    with pytest.raises(TimeoutError):
        trial.capture(1, one)
    assert set(proofs(trial.root / "relay/1")) == {"1.hold", "grant"}
    with pytest.raises(ValueError, match="No signed delivery"):
        reopen(trial).recover()
    with pytest.raises(ValueError, match="No signed delivery"):
        reopen(trial).capture(1, one)
    assert local.call_count == 1
    lease = read(trial.root / "leases/001.json")
    assert lease["open"] and lease["held"] == ledger.CAP


@pytest.mark.parametrize(
    "target",
    [
        "lease",
        "signature",
        "witness",
        "grant",
        "hold",
        "usage",
        "patch",
        "grade",
        "rollback",
        "gap",
        "permission",
        "symlink",
        "extra",
    ],
)
def test_damage_cannot_restart_or_rebill(trial, scripted, target):
    trial.capture(1, one)
    trial.recover()
    lease = trial.root / "leases/001.json"
    wire = trial.root / "relay/1"
    delivery = trial.root / "deliveries/1"
    decision = trial.root / "decisions/1"
    if target == "rollback":
        for p in (lease, wire, delivery, decision):
            p.rename(trial.root.parent / p.parent.name)
    elif target == "gap":
        decision.unlink()
    elif target == "permission":
        delivery.chmod(0o644)
    elif target == "symlink":
        alternate = trial.root.parent / "copy"
        delivery.rename(alternate)
        delivery.symlink_to(alternate)
    elif target == "extra":
        identity.exclusive(wire / "2.hold", b"{}")
    else:
        path, keys = {
            "lease": (lease, ["held"]),
            "signature": (delivery, ["signature", "signature"]),
            "witness": (trial.witness / "1", ["payload", "lease"]),
            "grant": (wire / "grant", ["payload", "lease"]),
            "hold": (wire / "1.hold", ["payload", "ceiling"]),
            "usage": (wire / "1.settled", ["payload", "charge"]),
            "patch": (delivery, ["data", "patch"]),
            "grade": (decision, ["grade", "ci_ms"]),
        }[target]
        data = read(path)
        obj = data
        for k in keys[:-1]:
            obj = obj[k]
        obj[keys[-1]] = "a" * 128 if target == "signature" else 0
        path.write_text(encode(data))
    with pytest.raises((InvalidSignature, PermissionError, ValueError)):
        reopen(trial).recover()
    with pytest.raises((InvalidSignature, PermissionError, ValueError)):
        reopen(trial).capture(1, one)
    assert len(scripted) == 1


def test_one_writer_wrong_identity_and_no_reinitialization(trial):
    with trial.locked(), pytest.raises(BlockingIOError):
        reopen(trial).recover()
    other = Rehearsal(trial.root, trial.witness, Ed25519PrivateKey.generate())
    with pytest.raises(InvalidSignature):
        other.recover()
    with pytest.raises(FileExistsError):
        reopen(trial).create()
    with pytest.raises(ValueError):
        Rehearsal(identity.ROOT, trial.witness, trial.key)
    with pytest.raises(ValueError):
        Rehearsal(Path.cwd() / "ledger", trial.witness, trial.key)


def test_private_errors_have_only_fixed_fields(trial):
    trace = Trace(trial.root / "events.jsonl", 38, 38)
    secret = "/private/example?auth=CANARY\nforged entry"
    for failure in (ValueError(secret), OSError(secret), WorkerFailure(secret)):
        with pytest.raises(type(failure)), trace.at("receive", 10):
            raise failure
    text = trace.path.read_text()
    assert "CANARY" not in text and "private" not in text
    assert len(events(trial)) == 6 and trace.path.stat().st_mode & 0o777 == 0o600
    assert [ev["reason"] for ev in events(trial) if "reason" in ev] == [
        "VALIDATION",
        "IO",
        "OTHER",
    ]
    with pytest.raises(ValueError):
        trace.emit(secret, "OK")


@pytest.mark.parametrize("corrupt", [False, True])
def test_interrupt_between_fsync_and_rename(trial, scripted, monkeypatch, corrupt):
    trial.capture(1, one)
    lease = trial.root / "leases/001.json"
    draft = lease.with_suffix(".new")
    with monkeypatch.context() as ctx:
        ctx.setattr(os, "replace", Mock(side_effect=InterruptedError))
        with pytest.raises(InterruptedError):
            trial.recover()
    original = read(lease)
    assert original["open"] and draft.is_file()
    expected = read(draft)
    monkeypatch.setattr(worker, "grade", Mock(side_effect=AssertionError("double grade")))
    if corrupt:
        draft.write_text(encode(dict(expected, held=0)))
        with pytest.raises(ValueError, match="Conflicting draft"):
            reopen(trial).recover()
        assert read(lease) == original and draft.is_file()
    else:
        assert reopen(trial).recover().rows == [expected]
        assert not draft.exists() and read(lease) == expected
    assert len(scripted) == 1


def test_unbillable_reply_freezes_before_retry(trial, monkeypatch):
    status, mime, body = response(1)
    bad = body.replace(b'"input_tokens": 101', b'"input_tokens": 1048577')
    assert body != bad
    local = Mock(return_value=(status, mime, bad))
    monkeypatch.setattr(gate.Loopback, "exchange", local)
    with pytest.raises(subprocess.CalledProcessError):
        trial.capture(1, one)
    assert set(proofs(trial.root / "relay/1")) == {"grant", "1.hold"}
    with pytest.raises(ValueError, match="No signed delivery"):
        reopen(trial).recover()
    assert read(trial.root / "leases/001.json")["held"] == ledger.CAP
    assert local.call_count == 1


def test_native_quantity_stage_three_control(tmp_path):
    # Counterfactual with synthetic prior milestones, never the original model trajectory.
    slot = ledger.SCHEDULE[37]
    chain = [baseline()]
    for stage in (1, 2):
        chain.append(chain[-1] | changes("quantity", stage))
    edits = {k: v for k, v in changes("quantity", 3).items() if chain[-1].get(k) != v}
    trace = Trace(tmp_path / "events", 38, 38)
    identity.exclusive(trace.path, b"")
    lease = make_lease(position=38, attempt=38, slot=ledger.name(slot))
    with script(slot, edits, chain[-1]) as (port, requests):
        relay = TracedGate(
            tmp_path / "relay",
            Ed25519PrivateKey.generate(),
            lease,
            slot,
            tickets.prompt("quantity", 3),
            lease["contract"],
            gate.Loopback(port),
            trace=trace,
        )
        after, raw = worker.native(relay, chain)
        bill = relay.reconcile(raw)
        assert bill["requests"] == len(requests) == 5
    assert after == chain[-1] | edits
    grade = worker.grade(slot, chain[-1], {k: v.decode() for k, v in edits.items()}, raw, trace)
    assert all(grade["gates"].values())


def test_post_start_guard_remains_active():
    # The original registration is still valid and its single-use start is consumed.
    assert (ROOT / claim.MARKER).is_file()
    record = registry.verify()
    with pytest.raises(ValueError, match="Executors or material changed"):
        registry.check(record)


def test_restore_all_arms_without_reissued_sessions(trial, scripted):
    for expected in range(1, 4):
        reopen(trial).capture(1, one)
        result = reopen(trial).recover()
        assert result.state["done"] == expected
    assert len(scripted) == 3
    assert result.seeds == {"quantity": dict(files=1024, ms=1)}
    assert all(len(result.chains["quantity", arm]) == 2 for arm in "NGB")
    assert result.state["spent"] == sum(r["bill"]["cost_nusd"] for r in result.rows)
    assert result.rows[-1]["prior"] == digest(result.rows[-2])
    assert result.state == reopen(trial).recover().state


def test_last_affordable_hold_and_no_further_send(tmp_path):
    trace = Trace(tmp_path / "events", 1, 1)
    identity.exclusive(trace.path, b"")
    lease = make_lease(previous_nusd=ledger.LIMIT - ledger.CAP)
    local = Mock(kind="loopback")
    local.exchange.return_value = response(1, True)
    relay = TracedGate(
        tmp_path / "relay",
        Ed25519PrivateKey.generate(),
        lease,
        ledger.SCHEDULE[0],
        tickets.prompt("quantity", 1),
        lease["contract"],
        local,
        trace=trace,
    )
    exchange(relay, 1)
    assert read(relay.folder / "1.hold")["payload"]["ceiling"] == 10_000_000_000
    with pytest.raises(ValueError, match="Insufficient balance"):
        exchange(relay, 2)
    assert local.exchange.call_count == 1 and not (relay.folder / "2.hold").exists()
    assert json.loads(trace.path.read_bytes().splitlines()[-1])["reason"] == "RESERVE_LIMIT"
