"""Run the unchanged P1.6 dsh schedule with the P1.7 sender, witness and indexer."""

import os
import sys
import tempfile
import traceback
from collections import Counter
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cairn.history_index import build
from cloud.codex.p15 import gate
from cloud.codex.p15b.common import read, send
from cloud.codex.p16.events import reason
from cloud.codex.p16.history import opened
from cloud.codex.p17.authority import witness
from cloud.codex.p17.recovery import Fenced
from evaluation.development.flash.construction.trial import host, ledger
from evaluation.development.flash.construction.trial.base import digest, encode

from . import p16_stack, p16_stress

# Substitute only the test module in the original, disconnected worker command.
command = p16_stack.command
coordinator = p16_stack.coordinator
session = p16_stack.session
audit = p16_stress.audit
stress = p16_stress.stress


def sessions():
    seen = set()
    built = []

    def publish(owner, source, tests, depth):
        result = build(owner.bound, source, tests, depth)
        assert result["created"] == result["files"] >= 1024 and result["reused"] is False
        built.append(result["facts_sha256"])
        return result

    def measured(job):
        slot, lease = job["slot"], job["lease"]
        arm = slot["arm"]
        key = lease["contract"], "pair" if slot["stage"] == 1 else arm
        index = arm != "N"
        count = len(built)
        result = session(job)
        raw = result["raw"]
        assert len(built) - count == int(index and key not in seen)
        if index:
            assert raw["seed_reused"] == (key in seen)
            if key not in seen:
                assert raw["index"]["facts_sha256"] == built[-1]
                seen.add(key)
        else:
            assert raw["index"] is None
        return result

    with patch.object(host, "publish", publish), patch.object(p16_stack, "session", measured):
        p16_stack.main("sessions")


class Workers:
    """Drop the actual dsh/index namespace between rounds, keeping only the test DB."""

    def __init__(self):
        self.restarts = []
        self.parent = os.getpid()

    @contextmanager
    def connect(self, connection):
        with ExitStack() as self.stack:
            self.connection = connection
            self.run = self.stack.enter_context(coordinator(connection))
            yield self.execute

    def execute(self, relay, chain):
        return self.run(relay, chain)

    def rotate(self, position):
        assert os.getpid() == self.parent and position not in self.restarts
        self.stack.close()
        self.run = self.stack.enter_context(coordinator(self.connection))
        self.restarts.append(position)
        print("WORKER_RESTART", position, flush=True)


def exposure(rows):
    """Account for every attempt. Include retry work, count checks on delivered slots only."""
    totals = {}
    for row in rows:
        slot = ledger.SCHEDULE[row["position"] - 1]
        arm = slot["arm"]
        sample = totals.setdefault(
            arm,
            dict(
                attempts=0,
                delivered=0,
                setup_ms=0,
                dsh_ms=0,
                bridge_ms=0,
                checked=0,
                recalls=0,
                missing_checks=[],
            ),
        )
        raw = row["raw"]
        seen = raw["exposure"]
        sample["attempts"] += 1
        sample["setup_ms"] += raw["setup_ms"]
        sample["dsh_ms"] += raw["elapsed_ms"]
        sample["bridge_ms"] += seen["bridge_ms"]
        if not row["bill"]["lost"]:
            assert raw["recall"] is (arm != "N")
            assert arm == "B" or not seen["verdicts"]
            sample["delivered"] += 1
            sample["recalls"] += int(raw["recall"])
            checked = seen["verdicts"] == ["CHECKED"]
            sample["checked"] += int(checked)
            if arm == "B" and not checked:
                # Report counts and timings even if the final 24/24 assertion fails.
                sample["missing_checks"].append(
                    dict(
                        position=row["position"],
                        bridge_ms=seen["bridge_ms"],
                        dsh_ms=raw["elapsed_ms"],
                        assessments=raw["assessments"],
                        reviews=raw["reviews"],
                    )
                )
    return totals


def verify(authority, observed, history):
    """Recompute each authorization, stored response and final charge independently."""
    events = authority.audit()
    state = authority.current()["payload"]["state"]
    assert state["pending"] is None and state["ledger"] == history.state
    count = Counter(e["action"] for e in events)
    assert count["start"] == 1 and count["claim"] == state["generation"]
    assert (
        count["begin"]
        == count["decision"]
        == count["close"]
        == len(history.rows)
        == state["closed"]
    )
    assert count["dispatch"] == count["receipt"] == state["sent"]
    assert sum(e["cost"] for e in events if e["action"] == "close") == history.state["spent"]
    packets = {}
    i = 0
    for event in events:
        if event["action"] == "begin":
            row = history.rows[i]
            i += 1
            assert event["contract"] == row["contract"] and i == row["attempt"]
        if event["action"] == "dispatch":
            n = event["n"]
            key = f"{i}.{n}"
            assert key not in packets and digest(opened(row)) == event["lease"]
            assert row["raw"]["meter"][2 * (n - 1)] == dict(
                n=n, reserve=ledger.CAP, ceiling=event["ceiling"]
            )
            packets[key] = event["body"]
        if event["action"] == "close":
            assert event["chain"] == digest(row) and event["cost"] == row["bill"]["cost_nusd"]
    assert packets == {p.name: read(p) for p in observed.iterdir()}
    indexes = [
        r["raw"]["index"]
        for r in history.rows
        if r["raw"]["index"] is not None and not r["raw"]["seed_reused"]
    ]
    return dict(
        count,
        signed=len(events),
        indexes=len(indexes),
        index_ms=sum(x["ms"] for x in indexes),
        arms=exposure(history.rows),
    )


def preflight(run, trial_type, authority, pool):
    """Native loss, retry, shared G/B index, and real exit after the B checkpoint."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        observed = base / "arrivals"
        observed.mkdir(mode=0o700)
        trial = trial_type(base / "trial", base / "witness", Ed25519PrivateKey.generate())
        trial.create()
        history = trial.recover()
        for attempt, pos in enumerate([1, 1, 2, 3], 1):
            slot = ledger.SCHEDULE[pos - 1]
            before = history.chains[slot["feature"], slot["arm"]][-1]
            changes = p16_stress.changes(slot["feature"], 1)
            edits = {p: v for p, v in changes.items() if before.get(p) != v}
            print("PREFLIGHT", pos, attempt, flush=True)
            endpoint = p16_stress.endpoint(
                trial, observed, attempt, slot, edits, before, attempt == 1
            )

            def capture(endpoint=endpoint, pos=pos):
                with endpoint as port:
                    trial.capture(port, run)
                if pos == 3:
                    os._exit(p16_stress.EXIT)

            if pos == 3:
                p16_stress.crash(capture)
            else:
                capture()
            with patch.object(gate.Loopback, "exchange", side_effect=AssertionError("resend")):
                history = trial.recover()
            assert history.state["done"] == (0 if attempt == 1 else pos)
            if attempt > 1:
                assert all(history.rows[-1]["grade"]["gates"].values())
        pool.rotate(3)
        assert trial.recover().rows == history.rows
        report = verify(authority, observed, history)
        assert report["indexes"] == 1 and report["dispatch"] == 16
        assert report["arms"]["B"]["checked"] == 1
        print("PREFLIGHT_OK", encode(report), flush=True)


def controller(group):
    pool = Workers()

    def exercise(run):
        with witness() as authority:

            class Supervisor:
                # Each operation takes a fresh handle. No handles are reused across handoffs.
                def __init__(self, root, local, key):
                    self.root = root
                    self.args = (root, local, key, authority)

                def create(self):
                    Fenced(*self.args).create()

                def capture(self, port, run):
                    Fenced(*self.args).capture(port, run)

                def recover(self):
                    history = Fenced(*self.args).recover()
                    pos = history.state["done"]
                    if pos in (18, 36, 54) and pos not in pool.restarts:
                        pool.rotate(pos)
                    return history

            def audited(trial, observed, history):
                result = audit(trial, observed, history)
                report = verify(authority, observed, history)
                assert report["dispatch"] == result["arrivals"] == 366
                assert report["indexes"] == 42 and pool.restarts == [18, 36, 54]
                print("FENCED", encode(dict(report, restarts=pool.restarts)), flush=True)
                for arm in "NGB":
                    sample = report["arms"][arm]
                    assert sample["delivered"] == 24 and sample["attempts"] == 26
                    assert sample["recalls"] == (0 if arm == "N" else 24)
                assert report["arms"]["B"]["checked"] == result["checked"] == 24
                return result

            if group == "preflight":
                preflight(run, Supervisor, authority, pool)
                return
            # Keep the exact old test inputs, checks, interruptions, comparator and grader.
            with (
                patch.object(p16_stress, "Rehearsal", Supervisor),
                patch.object(p16_stress, "audit", audited),
            ):
                stress(run)

    with (
        patch.object(p16_stack, "coordinator", pool.connect),
        patch.object(p16_stress, "stress", exercise),
    ):
        p16_stack.main("controller")


def main(role, group):
    assert __debug__ and group in ("preflight", "stress")

    def launch(role, ipc):
        args = command(role, ipc)
        assert args[-2:] == ["tests.integration.p16_stack", role]
        return [*args[:-2], "tests.integration.p17_stack", role, group]

    with patch.object(p16_stack, "command", launch):
        if role == "controller":
            controller(group)
        elif role == "sessions":
            sessions()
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
                "p17_stack.py",
                "p16_stack.py",
                "p16_stress.py",
                "recovery.py",
                "authority.py",
                "ledger.py",
                "history.py",
                "gate.py",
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
