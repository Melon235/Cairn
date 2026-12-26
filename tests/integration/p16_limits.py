"""Negative controls separate from the longitudinal stress rehearsal."""

import os
from unittest.mock import Mock, patch

import pytest

from cloud.codex.p15 import gate, identity
from cloud.codex.p15b.common import read
from cloud.codex.p16 import recovery, worker
from cloud.codex.p16.events import TracedGate
from cloud.codex.p16.history import proofs
from evaluation.development.flash.construction.trial import ledger

from .p16_case import exchange, fake_grade, one, reopen, response, transcript
from .p16_case import isolated as isolated
from .p16_case import trial as trial
from .p16_stress import EXIT, crash


@pytest.mark.parametrize(
    "point,arrivals,receipts",
    [
        ("lease", 0, set()),
        ("grant", 0, {"grant"}),
        ("hold", 0, {"grant", "1.hold"}),
        ("in_flight", 1, {"grant", "1.hold"}),
        ("settled", 1, {"grant", "1.hold", "1.settled"}),
        ("torn_checkpoint", 1, {"grant", "1.hold", "1.settled"}),
    ],
)
def test_no_send_without_a_complete_checkpoint(trial, point, arrivals, receipts):
    """Crash either side of the send. Observations survive the child, its mocks do not."""
    arrival = trial.root.parent / "observed"
    path = trial.root / "leases/001.json"

    def run_child():
        record, save = TracedGate.record, recovery.save

        def persist(target, data):
            if point == "lease" and target == trial.witness / "1":
                os._exit(EXIT)
            if point == "torn_checkpoint" and target == trial.root / "deliveries/1":
                identity.exclusive(target, b'{"data":')
                os._exit(EXIT)
            save(target, data)

        def stop_at_receipt(self, name, data):
            record(self, name, data)
            if name == point or name == f"1.{point}":
                os._exit(EXIT)

        def dispatched(self, raw):
            identity.exclusive(arrival, b"1")
            if point == "in_flight":
                os._exit(EXIT)
            return response(1)

        with (
            patch.object(recovery, "save", persist),
            patch.object(TracedGate, "record", stop_at_receipt),
            patch.object(gate.Loopback, "exchange", dispatched),
        ):
            trial.capture(1, one)

    crash(run_child)
    assert int(arrival.exists()) == arrivals
    folder = trial.root / "relay/1"
    assert (set(proofs(folder)) if folder.exists() else set()) == receipts
    lease = read(path)
    assert lease["open"] and lease["held"] == ledger.CAP
    with patch.object(gate.Loopback, "exchange", side_effect=AssertionError("resend")) as send:
        for _ in range(2):
            with pytest.raises(ValueError):
                reopen(trial).recover()
            with pytest.raises(ValueError):
                reopen(trial).capture(1, one)
        send.assert_not_called()
    assert read(path) == lease and not list((trial.root / "decisions").iterdir())


def lost(relay, chain):
    with pytest.raises(gate.NoResponse):
        exchange(relay, 1)
    return transcript(relay, chain, lost=True)


def test_seventh_loss_cannot_create_another_retry(trial, monkeypatch):
    monkeypatch.setattr(worker, "grade", fake_grade)
    for position in range(1, 8):
        with patch.object(gate.Loopback, "exchange", side_effect=gate.NoResponse) as send:
            reopen(trial).capture(1, lost)
            send.assert_called_once()
        if position == 7:
            break
        first = reopen(trial).recover()
        assert first.state["retry"] and first.state["extras"] == position - 1
        with patch.object(gate.Loopback, "exchange", return_value=response(1)) as send:
            reopen(trial).capture(1, one)
            send.assert_called_once()
        closed = reopen(trial).recover()
        assert closed.state["extras"] == closed.state["done"] == position
    with pytest.raises(ValueError, match="Unapproved further retry"):
        reopen(trial).recover()
    with pytest.raises(ValueError, match="Outstanding lease"):
        reopen(trial).capture(1, one)
    pending = read(trial.root / "leases/013.json")
    assert pending["held"] == ledger.CAP and pending["open"]
    assert pending["previous_nusd"] == closed.state["spent"]
    assert not (trial.root / "leases/014.json").exists()


def test_retry_cannot_retry_again(trial):
    with patch.object(gate.Loopback, "exchange", side_effect=gate.NoResponse) as send:
        trial.capture(1, lost)
        assert reopen(trial).recover().state["retry"]
        with pytest.raises(ValueError, match="Ambiguous exchange"):
            reopen(trial).capture(1, lost)
        with pytest.raises(ValueError, match="No signed delivery"):
            reopen(trial).capture(1, one)
        assert send.call_count == 2
    retry = read(trial.root / "leases/002.json")
    assert retry["open"] and retry["held"] == retry["previous_nusd"] == ledger.CAP


def flood(relay, chain):
    """Fifteen valid, high-usage responses on the original signed wire."""
    for n in range(1, 16):
        exchange(relay, n)
    tree, raw = transcript(relay, chain)
    request, reply = raw["events"]
    events = []
    for i, (seen, fields) in enumerate(zip(relay.sent, relay.replies, strict=True), 1):
        events.append(dict(request | seen, n=i))
        events.append(dict(reply | fields, n=i))
    return tree, dict(raw, events=events)


def test_cumulative_cap_survives_recovery(trial, monkeypatch):
    # Charge the maximum input at peak tariff. 30 fit, the next full hold cannot fit.
    replies = []
    for n in range(1, 16):
        status, mime, body = response(n, tool=n < 15)
        body = body.replace(f'"input_tokens": {100 + n}'.encode(), b'"input_tokens": 1048576')
        replies.append((status, mime, body))
    monkeypatch.setattr(worker, "grade", fake_grade)
    send = Mock(side_effect=replies * 2)
    monkeypatch.setattr(gate.Loopback, "exchange", send)
    cost = 1048576 * 300 + 5 * 1200
    for i in (1, 2):
        reopen(trial).capture(1, flood)
        restored = reopen(trial).recover()
        assert restored.state["spent"] == 15 * i * cost
    assert 29 * cost + ledger.CAP <= ledger.LIMIT < 30 * cost + ledger.CAP
    assert restored.rows[-1]["bill"]["maximum_nusd"] == 29 * cost + ledger.CAP
    for _ in range(2):
        with pytest.raises(ValueError, match="No authorized start"):
            reopen(trial).capture(1, one)
    assert send.call_count == 30 and not (trial.root / "leases/003.json").exists()
    assert reopen(trial).recover().state["spent"] == 30 * cost


@pytest.mark.parametrize("count,tokens", [(24, 5), (12, 2048)])
def test_per_session_limits_stop_before_hold(trial, monkeypatch, count, tokens):
    status, mime, body = response(1, tool=True)
    body = body.replace(b'"output_tokens": 5', f'"output_tokens": {tokens}'.encode())
    send = Mock(return_value=(status, mime, body))
    monkeypatch.setattr(gate.Loopback, "exchange", send)

    def too_many(relay, chain):
        for n in range(1, count + 2):
            exchange(relay, n)

    with pytest.raises(ValueError, match="Quota"):
        trial.capture(1, too_many)
    assert send.call_count == count
    assert not (trial.root / "relay/1" / f"{count + 1}.hold").exists()
    with pytest.raises(ValueError, match="No signed delivery"):
        reopen(trial).recover()


def test_duplicate_sequence_fails_before_transport(trial, monkeypatch):
    send = Mock(return_value=response(1, tool=True))
    monkeypatch.setattr(gate.Loopback, "exchange", send)

    def duplicate(relay, chain):
        exchange(relay, 1)
        exchange(relay, 1)

    with pytest.raises(ValueError, match="Quota"):
        trial.capture(1, duplicate)
    with pytest.raises(ValueError, match="No signed delivery"):
        reopen(trial).capture(1, one)
    send.assert_called_once()
    assert set(proofs(trial.root / "relay/1")) == {"grant", "1.hold", "1.settled"}
