"""Offline witness controls. Exercise all inherited limit cases through the new sender."""

import os
import shutil
from unittest.mock import patch

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloud.codex.p15b.common import read
from cloud.codex.p16 import recovery as old
from cloud.codex.p17.authority import witness
from cloud.codex.p17.recovery import Fenced
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import digest

from . import p16_case, p16_limits
from .p16_case import exchange, one
from .p16_case import isolated as isolated
from .p16_case import scripted as scripted
from .p16_case import (
    test_damage_cannot_restart_or_rebill as test_damage_cannot_restart_or_rebill,
)
from .p16_case import (
    test_first_loss_preserves_cap_and_retry_across_reopen as test_first_loss_preserves_cap_and_retry_across_reopen,
)
from .p16_case import (
    test_grade_failure_and_crash_before_close as test_grade_failure_and_crash_before_close,
)
from .p16_case import (
    test_interrupt_between_fsync_and_rename as test_interrupt_between_fsync_and_rename,
)
from .p16_case import (
    test_private_errors_have_only_fixed_fields as test_private_errors_have_only_fixed_fields,
)
from .p16_case import (
    test_restore_all_arms_without_reissued_sessions as test_restore_all_arms_without_reissued_sessions,
)
from .p16_case import (
    test_ten_settled_no_delivery_stays_frozen as test_ten_settled_no_delivery_stays_frozen,
)
from .p16_case import (
    test_unbillable_reply_freezes_before_retry as test_unbillable_reply_freezes_before_retry,
)
from .p16_case import (
    test_unknown_charge_is_never_a_retry as test_unknown_charge_is_never_a_retry,
)
from .p16_limits import (
    test_cumulative_cap_survives_recovery as test_cumulative_cap_survives_recovery,
)
from .p16_limits import (
    test_duplicate_sequence_fails_before_transport as test_duplicate_sequence_fails_before_transport,
)
from .p16_limits import (
    test_no_send_without_a_complete_checkpoint as test_no_send_without_a_complete_checkpoint,
)
from .p16_limits import (
    test_per_session_limits_stop_before_hold as test_per_session_limits_stop_before_hold,
)
from .p16_limits import (
    test_retry_cannot_retry_again as test_retry_cannot_retry_again,
)
from .p16_limits import (
    test_seventh_loss_cannot_create_another_retry as test_seventh_loss_cannot_create_another_retry,
)
from .p16_stress import EXIT, crash


def reopen(trial):
    return Fenced(trial.root, trial.witness, trial.key, trial.authority)


@pytest.fixture
def trial(tmp_path, monkeypatch):
    monkeypatch.setattr(p16_case, "reopen", reopen)
    monkeypatch.setattr(p16_limits, "reopen", reopen)
    with witness() as authority:
        trial = Fenced(
            tmp_path / "data", tmp_path / "witness", Ed25519PrivateKey.generate(), authority
        )
        trial.create()
        yield trial


def count(trial, action):
    return sum(e["action"] == action for e in trial.authority.audit())


def test_no_stale_claim_or_repeated_start(trial, scripted):
    stale = reopen(trial)
    trial.recover()
    with pytest.raises(ValueError, match="Witness refused"):
        stale.capture(1, one)
    with pytest.raises(ValueError, match="Already started"):
        reopen(trial).create()
    assert count(trial, "start") == 1 and not scripted


@pytest.mark.parametrize("send", [False, True])
def test_two_claimants_from_same_tip(trial, scripted, send, monkeypatch):
    from cloud.codex.p15 import gate

    arrived = trial.root.parent / "received"
    exchange_local = gate.Loopback.exchange

    def record(receiver, body):
        # Survive the children. Append even on a duplicate so it cannot be hidden by a lock.
        with arrived.open("ab") as out:
            out.write(b"1")
            out.flush()
            os.fsync(out.fileno())
        return exchange_local(receiver, body)

    monkeypatch.setattr(gate.Loopback, "exchange", record)

    # Both children inherit the same signed tip. One may arrive late after unlock.
    r, w = os.pipe()
    children = []
    for _ in range(2):
        pid = os.fork()
        if pid == 0:
            try:
                os.close(w)
                assert os.read(r, 1) == b"x"
                if send:
                    trial.capture(1, one)
                else:
                    trial.recover()
                os._exit(0)
            except BlockingIOError:
                os._exit(2)
            except ValueError as exc:
                if exc.args == ("Witness refused",):
                    os._exit(2)
            finally:
                os._exit(3)
        children.append(pid)
    os.close(r)
    os.write(w, b"xx")
    os.close(w)
    assert sorted(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) for pid in children) == [
        0,
        2,
    ]
    assert count(trial, "claim") == 1 and count(trial, "dispatch") == int(send)
    assert arrived.exists() == send
    if send:
        assert arrived.read_bytes() == b"1" and count(trial, "receipt") == 1
        assert reopen(trial).recover().state["done"] == 1
        assert count(trial, "close") == 1 and arrived.read_bytes() == b"1"


def test_child_cannot_use_inherited_route(trial, scripted):
    def run(relay, chain):
        assert relay.owner[0] == os.getpid()
        pid = os.fork()
        if pid == 0:
            try:
                exchange(relay, 1)
            except ValueError as exc:
                if exc.args == ("Stale sender",):
                    os._exit(0)
            finally:
                os._exit(3)
        assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0
        assert count(trial, "dispatch") == 0
        return one(relay, chain)

    trial.capture(1, run)
    assert trial.recover().state["done"] == 1
    assert count(trial, "dispatch") == count(trial, "receipt") == len(scripted) == 1


def test_old_sender_rejected_after_handoff(trial, scripted):
    routes = []

    def keep(relay, chain):
        routes.append(relay)
        return one(relay, chain)

    trial.capture(1, keep)
    signed = reopen(trial).recover()
    assert signed.state["done"] == 1
    with pytest.raises(ValueError, match="Stale sender"):
        exchange(routes[0], 2)
    assert count(trial, "dispatch") == len(scripted) == 1


@pytest.mark.parametrize("rollback", ["data", "both", "all"])
def test_consistent_snapshot_rollback(trial, scripted, rollback):
    targets = [trial.root]
    if rollback != "data":
        targets.append(trial.witness)
    if rollback == "all":
        targets.append(trial.authority.root / "records")
    snapshot = trial.root.parent / "backup"
    for p in targets:
        shutil.copytree(p, snapshot / p.name)
    trial.capture(1, one)
    trial.recover()
    for p in targets:
        p.rename(p.with_suffix(".retained"))
        shutil.copytree(snapshot / p.name, p)
    for _ in range(2):
        with pytest.raises(ValueError, match="Witness refused|Rolled-back work"):
            reopen(trial).capture(1, one)
    assert len(scripted) == 1


@pytest.mark.parametrize("location", ["first", "last", "gap", "truncated", "changed_run"])
def test_missing_authority_or_corrupt_record(trial, location, scripted):
    trial.recover()
    records = sorted((trial.authority.root / "records").iterdir())
    if location == "first":
        records[0].write_bytes(b"{}")
    elif location == "gap":
        records[0].unlink()
    elif location == "last":
        records[-1].write_bytes(records[0].read_bytes())
    elif location == "truncated":
        records[-1].write_bytes(b"{")
    else:
        trial.binding = digest(["different-source-version"])
    with pytest.raises(ValueError):
        trial.capture(1, one)
    assert not scripted


def test_unreachable_authority_during_dispatch(trial, scripted):
    def sever(relay, chain):
        control = trial.authority.root / "control"
        control.rename(control.with_name("unavailable"))
        return one(relay, chain)

    with pytest.raises(OSError):
        trial.capture(1, sever)
    assert not scripted
    assert read(trial.root / "leases/001.json")["held"] == ledger.CAP
    with pytest.raises(OSError):
        reopen(trial)
    # An unrelated authority with a new test key cannot take over this run.
    with witness() as other:
        fresh = Fenced(trial.root, trial.witness, trial.key, other)
        with pytest.raises(ValueError, match="Wrong run"):
            fresh.recover()
        with pytest.raises(FileExistsError):
            fresh.create()
        assert other.current() is None


def test_replayed_authority_response_fails_freshness(trial):
    from cloud.codex.p17 import authority

    original = authority.receive
    packets = []

    def spy(pipe):
        resp = original(pipe)
        packets.append(resp)
        return packets[0]

    with patch.object(authority, "receive", spy):
        assert trial.authority.current() == trial.head
        from cryptography.exceptions import InvalidSignature

        with pytest.raises(InvalidSignature):
            trial.authority.current()
    assert len(packets) == 2 and packets[0]["record"] == packets[1]["record"]


@pytest.mark.parametrize("cut", ["decision", "closed", "ack_lost"])
def test_decision_and_close_are_idempotent(trial, scripted, cut):
    trial.capture(1, one)

    def interrupt():
        store = old.store

        def write(path, row):
            if cut == "decision":
                os._exit(EXIT)
            store(path, row)
            if cut == "closed":
                os._exit(EXIT)

        with patch.object(old, "store", write):
            trial.recover()
            os._exit(EXIT)

    crash(interrupt)
    before = read(trial.root / "decisions/1")
    assert read(trial.root / "leases/001.json")["open"] == (cut == "decision")
    assert count(trial, "close") == int(cut == "ack_lost")
    with patch.object(old.worker, "grade", side_effect=AssertionError("regrade")):
        first = reopen(trial).recover()
        assert reopen(trial).recover().state == first.state
    assert count(trial, "decision") == count(trial, "close") == len(scripted) == 1
    assert before == read(trial.root / "decisions/1")
    assert first.state == trial.authority.current()["payload"]["state"]["ledger"]


def test_removed_signed_decision_stays_frozen(trial, scripted):
    trial.capture(1, one)

    def interrupt():
        with patch.object(old, "store", side_effect=lambda *_: os._exit(EXIT)):
            trial.recover()

    crash(interrupt)
    (trial.root / "decisions/1").unlink()
    with patch.object(old.worker, "grade", side_effect=AssertionError("regrade")):
        for _ in range(2):
            with pytest.raises(ValueError, match="Missing or changed decision"):
                reopen(trial).recover()
    assert count(trial, "decision") == 1 and count(trial, "close") == 0 and len(scripted) == 1


def test_ambiguous_witness_commit_never_sends(trial, scripted):
    send = trial.append

    def lose_reply(action, **fields):
        send(action, **fields)
        if action == "dispatch":
            raise TimeoutError

    with patch.object(trial, "append", lose_reply), pytest.raises(TimeoutError):
        trial.capture(1, one)
    for _ in range(2):
        with pytest.raises(ValueError, match="No signed delivery"):
            reopen(trial).recover()
        with pytest.raises(ValueError, match="No signed delivery"):
            reopen(trial).capture(1, one)
    assert not scripted and count(trial, "dispatch") == 1
    assert read(trial.root / "leases/001.json")["held"] == ledger.CAP


@pytest.mark.parametrize("cut", ["missing", "bad_signature", "wrong_cost", "wrong_grant"])
def test_receipt_must_arrive_before_next_send(trial, scripted, cut):
    from cryptography.exceptions import InvalidSignature

    from cloud.codex.p15 import claim

    append = trial.append

    def broken(action, **fields):
        if action == "receipt":
            receipt = fields["proof"]
            if cut == "missing":
                return
            if cut == "bad_signature":
                fields["proof"] = dict(receipt, signature="00" * 64)
            else:
                changed = {"charge": 1} if cut == "wrong_cost" else {"grant": "1" * 64}
                fields["proof"] = claim.signed(dict(receipt["payload"], **changed), trial.key)
        return append(action, **fields)

    def two(relay, chain):
        exchange(relay, 1)
        exchange(relay, 2)
        raise AssertionError("Second send")

    with patch.object(trial, "append", broken), pytest.raises((ValueError, InvalidSignature)):
        trial.capture(1, two)
    assert count(trial, "dispatch") == len(scripted) == 1 and count(trial, "receipt") == 0
    assert not (trial.root / "relay/1/2.hold").exists()
    assert read(trial.root / "leases/001.json")["held"] == ledger.CAP
    with pytest.raises(ValueError, match="No signed delivery"):
        reopen(trial).recover()


def test_witness_cost_and_ceiling_are_exact(trial, scripted):
    trial.capture(1, one)
    pending = trial.state["pending"]
    assert pending["charged"] > 0
    with pytest.raises(ValueError, match="Dispatch rejected"):
        trial.append(
            "dispatch",
            n=2,
            body="0" * 64,
            lease=pending["lease"],
            grant=pending["grant"],
            ticket=read(trial.root / "relay/1/grant"),
            ceiling=ledger.CAP,
        )
    assert count(trial, "dispatch") == len(scripted) == 1
    history = trial.recover()
    assert history.state["spent"] == pending["charged"] == trial.state["ledger"]["spent"]
    assert count(trial, "receipt") == 1


def test_signed_checkpoint_with_missing_authority_cannot_be_replaced(trial, scripted):
    trial.capture(1, one)
    folder = trial.authority.root / "records"
    last = sorted(folder.iterdir())[-1]
    last.write_bytes(b"{")
    with pytest.raises(ValueError, match="Witness refused"):
        trial.recover()
    with pytest.raises(ValueError, match="Witness refused"):
        reopen(trial)
    assert len(scripted) == 1 and not (trial.root / "decisions/1").exists()


def test_live_stale_sender_loses_before_transport(trial, scripted):
    # Simulate a newer generation after losing the outer file lock. The route is still open.
    def attempt(relay, chain):
        assert not relay.closed
        trial.authority.append(trial.head, "claim")
        return one(relay, chain)

    with pytest.raises(ValueError, match="Witness refused"):
        trial.capture(1, attempt)
    assert count(trial, "dispatch") == 0 and not scripted
    with pytest.raises(ValueError, match="No signed delivery"):
        reopen(trial).recover()


def test_handoff_during_exchange_cannot_take_lock(trial, scripted):
    def guard(relay, chain):
        from cloud.codex.p15 import gate

        transport = gate.Loopback.exchange

        def competing(instance, wire):
            other = reopen(trial)
            with pytest.raises(BlockingIOError), other.authority.exclusive():
                raise AssertionError("Acquired witness during send")
            with pytest.raises(BlockingIOError):
                other.recover()
            return transport(instance, wire)

        with patch.object(gate.Loopback, "exchange", competing):
            return one(relay, chain)

    trial.capture(1, guard)
    assert trial.recover().state["done"] == 1
    assert count(trial, "dispatch") == len(scripted) == 1


def test_ack_lost_after_external_close(trial, scripted):
    from cloud.codex.p17.authority import Witness

    trial.capture(1, one)
    call = Witness._call

    def lose(instance, request):
        reply = call(instance, request)
        if request.get("event", {}).get("action") == "close":
            raise TimeoutError
        return reply

    with patch.object(Witness, "_call", lose), pytest.raises(TimeoutError):
        trial.recover()
    assert trial.state["pending"] and count(trial, "close") == 1
    with pytest.raises(ValueError, match="Witness refused"):
        trial.recover()
    assert reopen(trial).recover().state["done"] == 1
    assert count(trial, "close") == count(trial, "decision") == len(scripted) == 1


@pytest.mark.parametrize("point", ["begin", "decision"])
def test_authority_reply_lost_before_local_progress(trial, scripted, point):
    from cloud.codex.p17.authority import Witness

    call = Witness._call

    def drop(instance, request):
        result = call(instance, request)
        if request.get("event", {}).get("action") == point:
            raise TimeoutError
        return result

    with patch.object(Witness, "_call", drop), pytest.raises(TimeoutError):
        trial.capture(1, one)
        trial.recover()
    if point == "begin":
        assert not list((trial.root / "leases").iterdir()) and not scripted
        for _ in range(2):
            with pytest.raises(ValueError, match="Rolled-back work"):
                reopen(trial).capture(1, one)
        assert count(trial, "begin") == 1
    else:
        with patch.object(old.worker, "grade", side_effect=AssertionError("regrade")):
            assert reopen(trial).recover().state["done"] == 1
        assert count(trial, "decision") == count(trial, "close") == len(scripted) == 1


def test_bound_contract_cannot_change_between_arms(trial, scripted):
    trial.capture(1, one)
    trial.recover()
    with pytest.raises(ValueError, match="Contract drift"):
        trial.append("begin", contract="f" * 64)
    assert count(trial, "begin") == len(scripted) == 1


def test_absent_signer_cannot_restart_from_local_files(trial, scripted):
    trial.capture(1, one)
    public = trial.authority.public
    other_root = trial.root.parent / "unused"
    from cloud.codex.p17.authority import Witness

    with pytest.raises(OSError):
        Fenced(trial.root, trial.witness, trial.key, Witness(other_root, public))
    with witness() as new:
        with pytest.raises(ValueError, match="Wrong run"):
            Fenced(trial.root, trial.witness, trial.key, new).recover()
    assert len(scripted) == 1 and not (trial.root / "decisions/1").exists()
