"""Keep the unmodified schedule and sender. Restart both broker and worker at round boundaries."""

import os
import sys
import traceback
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from cloud.codex.p15b import regrade
from cloud.codex.p15b.common import send
from cloud.codex.p16.events import reason
from cloud.codex.p18.broker import running
from cloud.codex.p18.journal import ROOT as JOURNAL
from cloud.codex.p18.recovery import Replicated, sources
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import digest, encode, tree_hash

from . import p16_stack, p17_stack


def reassess(history):
    count = 0
    delivered = []
    with regrade.isolated() as compare:
        for row in history.rows:
            assert row["transport"] == "loopback"
            slot = ledger.SCHEDULE[row["position"] - 1]
            if row["bill"]["lost"]:
                assert row["grade"] is None
                continue
            k = slot["stage"]
            chain = history.chains[slot["feature"], slot["arm"]]
            before, after = chain[k - 1], chain[k]
            assert tree_hash(before) == row["raw"]["prior"]
            compare(slot, before, after, row["raw"], row["grade"])
            delivered.append([row["position"], tree_hash(before), tree_hash(after)])
            count += 1
            if count % 18 == 0:
                print("REGRADED", count, flush=True)
    assert count == history.state["done"]
    return count, digest(delivered)


def controller(group):
    initial = sources()
    print("REGISTERED", len(initial), digest(initial), flush=True)
    verify = p17_stack.verify
    broker = None

    @contextmanager
    def acquire():
        nonlocal broker
        with running() as broker:
            yield broker.client

    class Workers(p17_stack.Workers):
        def rotate(self, position):
            super().rotate(position)
            previous = broker.client.current()
            broker.restart()
            assert not broker.repaired and broker.client.current() == previous
            assert previous["payload"]["state"]["ledger"]["done"] == position
            print("REOPENED", position, previous["payload"]["serial"], flush=True)

    def independently_verify(authority, observed, history):
        assert authority is broker.client
        old = verify(authority, observed, history)
        tip = authority.current()
        events = broker.audit()
        assert old["signed"] == len(events) == tip["payload"]["serial"]
        assert broker.restarts == (1 if group == "preflight" else 3)
        assert sources() == initial
        count, artifacts = reassess(history)
        assert sources() == initial and broker.audit() == events and authority.current() == tip
        print(
            "REPLICATED",
            encode(
                dict(
                    manifest=digest(initial),
                    signer=digest(["test-only", authority.public]),
                    tip=digest(tip),
                    artifacts=artifacts,
                    events=len(events),
                    replayed=count,
                    restarts=broker.restarts,
                )
            ),
            flush=True,
        )
        return old

    with (
        patch.object(p17_stack, "Fenced", Replicated),
        patch.object(p17_stack, "witness", acquire),
        patch.object(p17_stack, "Workers", Workers),
        patch.object(p17_stack, "verify", independently_verify),
    ):
        p17_stack.controller(group)


def main(role, group):
    assert __debug__ and group in ("stress", "preflight")

    def launch(child, ipc):
        command = p17_stack.command(child, ipc)
        assert command[-2:] == ["tests.integration.p16_stack", child]
        if child == "controller":
            index = command.index("--remount-ro")
            command[index:index] = ["--bind", str(JOURNAL), str(JOURNAL)]
        return [*command[:-2], "tests.integration.p18_stack", child, group]

    with patch.object(p16_stack, "command", launch):
        if role == "controller":
            controller(group)
        elif role == "sessions":
            assert not JOURNAL.exists()
            p17_stack.sessions()
        else:
            assert role == "supervisor"
            p16_stack.main(role)


if __name__ == "__main__":
    os.umask(0o077)
    role, group = sys.argv[1:]
    try:
        main(role, group)
    except Exception as exc:
        for frame, line in traceback.walk_tb(exc.__traceback__):
            name = Path(frame.f_code.co_filename).name
            if name in {
                "p18_stack.py",
                "p17_stack.py",
                "p16_stack.py",
                "p16_stress.py",
                "recovery.py",
                "broker.py",
                "live.py",
                "journal.py",
                "history.py",
                "gate.py",
                "ledger.py",
                "authority.py",
                "regrade.py",
                "worker.py",
            }:
                print(
                    "FAULT",
                    name,
                    line,
                    reason(exc),
                    file=sys.stderr if role == "sessions" else sys.stdout,
                    flush=True,
                )
        if role == "sessions":
            send(dict(failure=reason(exc)))
        else:
            print("STOP", reason(exc), flush=True)
        raise SystemExit(1) from None
