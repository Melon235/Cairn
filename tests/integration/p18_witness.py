"""Independent live authority, durable replica and crash points. No transport needed."""

import os
import stat

import pytest

from cloud.codex.p18.broker import EXIT, STEPS, Broker, running

RUN = "a" * 64
ISSUER = "b" * 64


def begin(client):
    return client.append(None, "start", run=RUN, issuer=ISSUER)


def test_fresh_process_and_single_start():
    with running() as broker:
        client = broker.client
        start = begin(client)
        first = client.append(start, "claim")
        old = broker.proc.pid
        broker.restart()
        assert not broker.repaired and old != broker.proc.pid
        assert client.current() == first and broker.anchor.current() == first
        with pytest.raises(ValueError, match="Witness refused"):
            begin(client)
        with pytest.raises(ValueError, match="Witness refused"):
            client.append(start, "claim")
        assert [e["action"] for e in broker.audit()] == ["start", "claim"]


def test_competing_broker_and_replacement_do_not_drop_transport_lock():
    with running() as broker:
        tip = begin(broker.client)
        second = Broker(broker.client.root, broker.anchor)
        with pytest.raises(ValueError, match="Replica unavailable"):
            second.start()
        with broker.client.exclusive():
            broker.restart()
            with pytest.raises(BlockingIOError), broker.client.exclusive():
                pytest.fail("Duplicated authority")
        assert broker.client.current() == tip


@pytest.mark.parametrize("action", ["start", "claim"])
@pytest.mark.parametrize("step", STEPS)
def test_only_unreleased_tail_can_be_completed(step, action):
    with running() as broker:
        client = broker.client
        head = begin(client) if action == "claim" else None
        broker.restart((action, step))
        with pytest.raises((OSError, ValueError)):
            if head is None:
                begin(client)
            else:
                client.append(head, "claim")
        assert broker.proc.wait(timeout=10) == EXIT
        if step == "intent":
            assert broker.anchor.current() == head
            with pytest.raises(ValueError, match="Replica unavailable"):
                broker.restart()
            return
        signed = broker.anchor.current()
        broker.restart()
        assert broker.repaired == (step in {"signed", "copied"})
        assert client.current() == signed
        assert [e["action"] for e in broker.audit()] == (
            ["start", "claim"] if head else ["start"]
        )
        broker.restart()
        assert not broker.repaired and client.current() == signed


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "earlier",
        "changed",
        "extra",
        "link",
        "mode",
        "truncate_intent",
        "binding",
        "stamp",
        "last_stamp",
        "stamp_and_copy",
        "confirmed_tail",
        "both",
    ],
)
def test_rollback_or_corruption_refused(fault):
    with running() as broker:
        c = broker.client
        tip = c.append(begin(c), "claim")
        c.append(tip, "claim")
        broker.stop()
        old = c.root / "records" / "000001"
        tail = c.root / "records" / "000003"
        if fault == "missing":
            tail.unlink()
        elif fault == "earlier":
            old.unlink()
        elif fault == "changed":
            old.write_bytes(old.read_bytes() + b" ")
        elif fault == "extra":
            (c.root / "records" / "other").write_bytes(b"bad")
        elif fault == "link":
            old.unlink()
            old.symlink_to(broker.anchor.root / "records" / old.name)
        elif fault == "mode":
            old.chmod(stat.S_IRUSR | stat.S_IRGRP)
        elif fault == "truncate_intent":
            (c.root / "intents" / old.name).write_bytes(b"")
        elif fault == "binding":
            (c.root / "binding").write_bytes(b"{}")
        elif fault == "stamp":
            (broker.anchor.root / "confirmed" / old.name).write_bytes(b"{}")
        elif fault in {"last_stamp", "stamp_and_copy"}:
            (broker.anchor.root / "confirmed" / tail.name).unlink()
            if fault == "stamp_and_copy":
                tail.unlink()
        elif fault == "confirmed_tail":
            tail.unlink()
            (c.root / "intents" / tail.name).unlink()
        else:
            for path in (
                tail,
                c.root / "intents" / tail.name,
                broker.anchor.root / "records" / tail.name,
                broker.anchor.root / "confirmed" / tail.name,
            ):
                path.unlink()
        with pytest.raises(ValueError, match="Replica unavailable"):
            broker.start()
        assert broker.proc is None
        assert not os.path.islink(c.root)
