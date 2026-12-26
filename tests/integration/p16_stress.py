"""Full-schedule, synthetic P1.6 fault rehearsal. Only invoked by the offline supervisor."""

import json
import os
import re
import tempfile
import threading
import time
from collections import Counter
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloud.codex.p15 import gate
from cloud.codex.p15b.common import read, save
from cloud.codex.p16 import recovery, worker
from cloud.codex.p16.events import reason
from cloud.codex.p16.recovery import Rehearsal
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import encode, sha

from .dsh_transport import respond
from .dsh_yard_host_case import changes

# Two first-send losses per arm. No loss or retry on synthetic slot 38.
LOSSES = {1, 7, 20, 37, 57, 72}
CUTS = {
    "checkpoint": {3, 21, 38, 55},
    "grade": {6, 25, 43, 59},
    "decision": {10, 29, 47, 64},
    "draft": {14, 32, 50, 68},
    "closed": {18, 36, 54, 72},
}
EXIT = 73


def calls(slot, edits, before, n, messages):
    if n == 1:
        return [("catalog", dict(query="execute"))]
    if n == 2:
        return [("read", dict(file_path=p)) for p in edits if p in before]
    if n == 3:
        return [("write", dict(file_path=p, content=v.decode())) for p, v in edits.items()]
    if n == 4:
        if slot["arm"] == "B":
            ref = re.findall(r"V1-[a-f0-9]{16}", messages)[-1]
            return [("cairn_verify", dict(ref=ref))]
        return [("run_checks", {})]
    assert n == 5
    return []


@contextmanager
def endpoint(trial, observed, number, slot, edits, before, lost):
    """Count actual HTTP arrivals independently, including the deliberately dropped ones."""
    folder = trial.root / "relay" / str(number)
    arrivals = []
    errors = []

    class Local(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            try:
                body = self.rfile.read(int(self.headers["Content-Length"]))
                arrivals.append(sha(body))
                n = len(arrivals)
                save(observed / f"{number}.{n}", arrivals[-1])
                assert self.path == "/anthropic/v1/messages"
                assert self.headers["x-api-key"] == "synthetic-loopback-only"
                # The signed reservation must already be durable at the first byte of service.
                hold = read(folder / f"{n}.hold")["payload"]
                assert hold["n"] == n and hold["body"] == arrivals[-1]
                assert hold["reserve"] == ledger.CAP and hold["ceiling"] <= ledger.LIMIT
                messages = encode(json.loads(body)["messages"])
                assert ("Cairn project recall." in messages) == (slot["arm"] != "N")
                if lost:
                    assert n == 1
                    self.close_connection = True
                    return
                respond(
                    self, n, calls(slot, edits, before, n, messages), "Implemented and checked."
                )
            except Exception as exc:
                errors.append(reason(exc))
                self.send_error(400)

    with HTTPServer(("127.0.0.1", 0), Local) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.03,), daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()
    assert not errors and len(arrivals) == (1 if lost else 5)


def crash(operation):
    """Exit without unwinding the rehearsal lock. Only the supervisor retains the test key."""
    assert threading.active_count() == 1
    pid = os.fork()
    if pid == 0:
        try:
            operation()
        finally:
            os._exit(1)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == EXIT


def interrupted_recovery(trial, stage, number):
    lease = trial.root / "leases" / f"{number:03d}.json"
    decision = trial.root / "decisions" / str(number)

    def interrupt():
        def stop(*args):
            os._exit(EXIT)

        def close(path, row):
            assert path == lease
            if stage == "decision":
                stop()
            if stage == "draft":
                with patch.object(os, "replace", stop):
                    store(path, row)
            else:
                store(path, row)
                stop()

        store = recovery.store
        with patch.object(recovery, "store", close):
            if stage == "grade":
                with patch.object(worker, "grade", stop):
                    trial.recover()
            else:
                trial.recover()

    if stage != "checkpoint":
        crash(interrupt)
    assert read(lease)["open"] == (stage != "closed")
    assert decision.exists() == (stage in {"decision", "draft", "closed"})
    assert lease.with_suffix(".new").exists() == (stage == "draft")


def audit(trial, observed, history):
    """Reconcile final disk state, endpoint fingerprints, traces and frozen tariffs."""
    book = ledger.Journal(trial.root / "leases", "loopback")
    assert book.rows == history.rows
    state = ledger.reconcile(book.rows, complete=True)
    assert state == history.state == book.state
    assert state["extras"] == 6 and len(book.rows) == 78
    assert state["spent"] == 6 * 786432000 + 72 * 184500
    assert len(history.chains) == 18 and all(len(c) == 5 for c in history.chains.values())
    assert len(history.seeds) == 6
    expected = {}
    deliveries = []
    for row in book.rows:
        attempt = row["attempt"]
        requests = [e for e in row["raw"]["events"] if e["type"] == "request"]
        assert len(requests) == (1 if row["bill"]["lost"] else 5)
        for n, event in enumerate(requests, 1):
            expected[f"{attempt}.{n}"] = event["body_sha256"]
        if not row["bill"]["lost"]:
            deliveries.append(row)
    assert [r["position"] for r in deliveries] == list(range(1, 73))
    assert expected == {p.name: read(p) for p in observed.iterdir()}
    assert len(expected) == 366
    events = [
        json.loads(line) for line in (trial.root / "events.jsonl").read_bytes().splitlines()
    ]

    def successes(stage):
        return Counter(
            (e["attempt"], e["request"])
            for e in events
            if e["stage"] == stage and e["outcome"] == "OK"
        )

    holds = successes("hold")
    assert holds == successes("settled") + successes("lost")
    assert holds == Counter(tuple(map(int, name.split("."))) for name in expected)
    assert successes("commit") == Counter(
        (r["attempt"], r["bill"]["requests"]) for r in book.rows
    )
    assert len(successes("lost")) == 6
    return dict(
        positions=len(deliveries),
        attempts=len(book.rows),
        arrivals=len(expected),
        settled=len(successes("settled")),
        losses=len(successes("lost")),
        peak_nusd=max(r["bill"]["maximum_nusd"] for r in book.rows),
        cost_nusd=state["spent"],
        strict=sum(all(r["grade"]["gates"].values()) for r in deliveries),
        minimum=sum(r["grade"]["minimum"] == "pass" for r in deliveries),
        checked=sum("CHECKED" in r["raw"]["exposure"]["verdicts"] for r in deliveries),
    )


def stress(run):
    start = time.monotonic()
    key = Ed25519PrivateKey.generate()
    assert len(ledger.SCHEDULE) == 72 and ledger.STARTS == 78 and ledger.RETRIES == 6
    assert ledger.LIMIT == 10_000_000_000 and ledger.CAP == 786432000
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        observed = base / "arrivals"
        observed.mkdir(mode=0o700)

        def reopen():
            return Rehearsal(base / "trial", base / "witness", key)

        trial = reopen()
        trial.create()
        history = trial.recover()
        number = spent = 0
        cuts = Counter()
        for position, slot in enumerate(ledger.SCHEDULE, 1):
            feature, arm, stage = slot["feature"], slot["arm"], slot["stage"]
            before = history.chains[feature, arm][-1]
            edits = {p: v for p, v in changes(feature, stage).items() if before.get(p) != v}
            for lost in [True, False] if position in LOSSES else [False]:
                number += 1
                cut = next((k for k, v in CUTS.items() if position in v and not lost), None)
                print(
                    "BEGIN", position, number, "loss" if lost else cut or "normal", flush=True
                )

                server = endpoint(trial, observed, number, slot, edits, before, lost)

                def capture(server=server, cut=cut):
                    with server as port:
                        trial.capture(port, run)
                    if cut == "checkpoint":
                        os._exit(EXIT)

                if cut == "checkpoint":
                    crash(capture)
                else:
                    capture()
                with patch.object(
                    gate.Loopback, "exchange", side_effect=AssertionError("resend")
                ):
                    if cut:
                        interrupted_recovery(reopen(), cut, number)
                        cuts[cut] += 1
                    history = reopen().recover()
                row = history.rows[-1]
                assert row["attempt"] == number and row["position"] == position
                assert row["bill"]["lost"] is lost and row["previous_nusd"] == spent
                assert row["bill"]["cost_nusd"] == (ledger.CAP if lost else 184500)
                assert history.state["retry"] is lost and history.state[
                    "done"
                ] == position - int(lost)
                spent += row["bill"]["cost_nusd"]
                assert history.state["spent"] == spent <= ledger.LIMIT
                assert history.chains[feature, arm][-1] == (before if lost else before | edits)
                print(
                    "RESTORED",
                    position,
                    number,
                    spent,
                    round(time.monotonic() - start, 1),
                    flush=True,
                )
        assert cuts == {k: 4 for k in CUTS}
        assert reopen().recover().rows == history.rows
        try:
            reopen().capture(1, run)
        except ValueError as exc:
            assert exc.args == ("Completed",)
        else:
            raise AssertionError("Extra start")
        report = audit(trial, observed, history)
        report.update(cuts=dict(cuts), seconds=round(time.monotonic() - start, 2))
        print("VERIFIED", encode(report), flush=True)
        assert report["strict"] == report["minimum"] == 72
