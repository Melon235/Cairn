"""Drop the actual replica process in five protocol phases, then try to resume twice."""

import os
from collections import Counter
from unittest.mock import patch

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloud.codex.p15 import claim, gate
from cloud.codex.p15b.common import read, save
from cloud.codex.p16.history import proofs
from cloud.codex.p16.incident import verify_open
from cloud.codex.p18 import recovery
from cloud.codex.p18.broker import EXIT, STEPS, running
from cloud.codex.p18.recovery import Replicated
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import digest, sha

from .p16_case import exchange, one, response
from .p16_case import isolated as isolated
from .p16_case import scripted as scripted
from .p16_stress import EXIT as SESSION_EXIT
from .p16_stress import crash


@pytest.fixture
def run(tmp_path):
    with running() as broker:
        key = Ed25519PrivateKey.generate()

        def handle():
            return Replicated(tmp_path / "work", tmp_path / "witness", key, broker.client)

        handle().create()
        yield broker, handle


@pytest.mark.parametrize("action", ("begin", "dispatch", "receipt", "decision", "close"))
@pytest.mark.parametrize("step", STEPS)
def test_replica_death(run, scripted, action, step):
    broker, handle = run
    trial = handle()
    delivered = action in {"decision", "close"}
    if delivered:
        trial.capture(1, one)
    broker.restart((action, step))
    with pytest.raises((OSError, ValueError)):
        if delivered:
            trial.recover()
        else:
            trial.capture(1, one)
    assert broker.proc.wait(timeout=10) == EXIT
    sent = int(action in {"receipt", "decision", "close"})
    assert len(scripted) == sent
    with pytest.raises((OSError, ValueError)):
        handle()
    if step == "intent":
        # The replica does not even know if the signer saw the request.
        # No amount of reopening, waiting or re-reading the work tree grants a retry.
        for _ in range(2):
            with pytest.raises(ValueError, match="Replica unavailable"):
                broker.restart()
        assert len(scripted) == sent
        print("STOPPED", action, step, sent, flush=True)
        return
    broker.restart()
    assert broker.repaired == (step in {"signed", "copied"})
    with patch.object(gate.Loopback, "exchange", side_effect=AssertionError("Resend")):
        for _ in range(2):
            if delivered:
                recovered = handle().recover()
                assert recovered.state["done"] == 1 and not recovered.state["retry"]
                assert recovered.state["spent"] == recovered.rows[0]["bill"]["cost_nusd"] > 0
            else:
                for operation in (handle().recover, lambda: handle().capture(1, one)):
                    with pytest.raises(ValueError, match="Rolled-back work|No signed delivery"):
                        operation()
    counts = Counter(e["action"] for e in broker.audit())
    assert counts["begin"] == 1
    assert counts["receipt"] == sent and counts["dispatch"] == int(action != "begin")
    assert counts["decision"] == counts["close"] == int(delivered)
    state = broker.client.current()["payload"]["state"]
    if not delivered:
        assert not state["ledger"]["retry"] and state["ledger"]["done"] == 0
        if action != "begin":
            lease = read(trial.root / "leases" / "001.json")
            assert lease["held"] == ledger.CAP and lease["open"] is True
    assert len(scripted) == sent
    print("CLOSED" if delivered else "FROZEN", action, step, sent, flush=True)


@pytest.mark.parametrize(
    "fault",
    ("route", "spec", "version", "grant_extra", "stop_reason", "charge_type", "receipt_extra"),
)
def test_signed_shape_before_next_send(run, scripted, fault):
    _, handle = run
    trial = handle()
    append = trial.append
    grants = {
        "route": {"route": "different"},
        "spec": {"spec": "wrong"},
        "version": {"version": "other"},
        "grant_extra": {"unexpected": 1},
    }

    def malformed(action, **data):
        if action == "dispatch" and fault in grants:
            payload = data["ticket"]["payload"] | grants[fault]
            data["ticket"] = claim.signed(payload, trial.key)
            data["grant"] = digest(data["ticket"])
        if action == "receipt" and fault not in grants:
            payload = data["proof"]["payload"].copy()
            if fault == "stop_reason":
                payload.update(why="unknown")
            elif fault == "charge_type":
                payload.update(charge=float(payload["charge"]))
            else:
                payload.update(unexpected=1)
            data["proof"] = claim.signed(payload, trial.key)
        return append(action, **data)

    def two(relay, chain):
        exchange(relay, 1)
        exchange(relay, 2)
        raise AssertionError("Second send")

    with patch.object(trial, "append", malformed), pytest.raises(ValueError):
        trial.capture(1, two)
    assert len(scripted) == int(fault not in grants)
    assert not list((trial.root / "deliveries").iterdir())
    with pytest.raises(ValueError, match="No signed delivery"):
        handle().recover()


def test_old_handle_new_sources_refused_without_transport(run, scripted):
    broker, handle = run
    trial = handle()
    observed = recovery.sources()
    observed["src/cairn/guided/words.py"] = [0, "a" * 64]
    with patch.object(recovery, "sources", return_value=observed):
        with pytest.raises(ValueError, match="Sources changed"):
            trial.capture(1, one)
        with pytest.raises(ValueError, match="Wrong run"):
            handle().recover()
    assert not scripted and len(broker.audit()) == 1


def test_replay_is_read_only_when_replica_unavailable(run, scripted):
    broker, handle = run
    trial = handle()
    trial.capture(1, one)
    old = read(trial.root / "deliveries" / "1")
    broker.stop()
    with pytest.raises(OSError):
        trial.recover()
    assert read(trial.root / "deliveries" / "1") == old
    assert not list((trial.root / "decisions").iterdir())
    broker.restart()
    with patch.object(gate.Loopback, "exchange", side_effect=AssertionError("Resend")):
        assert handle().recover().state["done"] == 1
    assert len(scripted) == 1


@pytest.mark.parametrize("socket_name", ["control", "release"])
def test_live_service_required_after_restart(run, scripted, socket_name):
    broker, handle = run
    trial = handle()
    address = broker.anchor.root / socket_name
    address.rename(address.with_name("disconnected"))
    with pytest.raises(ValueError):
        trial.capture(1, one)
    assert not scripted
    with pytest.raises(ValueError, match="Replica unavailable"):
        broker.restart()


def test_receipt_challenge_replay(run, monkeypatch):
    from cryptography.exceptions import InvalidSignature

    from cloud.codex.p18 import live

    broker, _ = run
    received = []
    real = live.receive

    def replay(pipe):
        received.append(real(pipe))
        return received[0]

    monkeypatch.setattr(live, "receive", replay)
    assert live.status(broker.anchor)["serial"] == 1
    with pytest.raises(InvalidSignature):
        live.status(broker.anchor)
    assert received[0] != received[1]


def test_tenth_receipt_without_delivery_at_synthetic_position_38(run, scripted, monkeypatch):
    # Fresh keys and generated work only. No formal lease, data, fees or model.
    broker, handle = run
    for i in range(1, 38):
        handle().capture(1, one)
        closed = handle().recover()
        assert closed.state["done"] == i
        if i in (18, 36):
            broker.restart()
    assert len(scripted) == 37 and len(closed.rows) == 37
    original = handle()
    observed = original.root.parent / "received"
    observed.mkdir(mode=0o700)

    def loopback(self, raw):
        n = len(list(observed.iterdir())) + 1
        save(observed / str(n), sha(raw))
        return response(n, True)

    def cut(relay, chain):
        for n in range(1, 11):
            exchange(relay, n)
        os._exit(SESSION_EXIT)

    monkeypatch.setattr(gate.Loopback, "exchange", loopback)
    crash(lambda: original.capture(1, cut))
    lease = read(original.root / "leases" / "038.json")
    assert lease["position"] == lease["attempt"] == 38 and lease["open"] is True
    wire = proofs(original.root / "relay" / "38")
    pending = verify_open(closed, lease, wire)
    assert pending["tool_use"] == pending["holds"] == 10 and pending["held_nusd"] == ledger.CAP
    for _ in range(2):
        broker.restart()
        for operation in (handle().recover, lambda: handle().capture(1, one)):
            with pytest.raises(ValueError, match="No signed delivery"):
                operation()
        assert lease == read(original.root / "leases" / "038.json")
        assert not (original.root / "leases" / "039.json").exists()
        assert not (original.root / "deliveries" / "38").exists()
    assert len(list(observed.iterdir())) == 10
    assert all(
        read(observed / str(n)) == wire[f"{n}.hold"]["payload"]["body"] for n in range(1, 11)
    )
    state = broker.client.current()["payload"]["state"]
    events = Counter(e["action"] for e in broker.audit())
    assert state["ledger"] == closed.state and not state["ledger"]["retry"]
    assert events["decision"] == events["close"] == 37
    assert events["receipt"] == events["dispatch"] == 47 and events["begin"] == 38
    assert state["pending"]["charged"] == pending["open_known_nusd"]
    print("SYNTHETIC_FROZEN", 37, 38, 10, flush=True)


@pytest.mark.parametrize("target", ["record", "intent", "live", "confirmation", "source"])
def test_pre_dispatch_integrity(run, scripted, target):
    broker, handle = run
    trial = handle()

    def interleave(relay, chain):
        # The fresh claim and lease have already been acquired. Damage an earlier
        # entry, leaving the current tip alone, before the very first exchange.
        folders = {
            "record": broker.client.root / "records",
            "intent": broker.client.root / "intents",
            "live": broker.anchor.root / "records",
            "confirmation": broker.anchor.root / "confirmed",
        }
        if target == "source":
            observed = recovery.sources()
            observed["src/cairn/guided/rank.py"] = [0, "f" * 64]
            with patch.object(recovery, "sources", return_value=observed):
                return one(relay, chain)
        (folders[target] / "000001").write_bytes(b"{}")
        return one(relay, chain)

    with pytest.raises(ValueError):
        trial.capture(1, interleave)
    assert not scripted
    assert not (trial.root / "relay" / "1" / "1.hold").exists()
    assert read(trial.root / "leases" / "001.json")["held"] == ledger.CAP
