"""Real dsh rehearsal on a synthetic longitudinal branch. Local responses only."""

import json
import os
import re
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from uuid import uuid4

from evaluation.development.flash.construction.study import plan
from evaluation.development.flash.construction.trial import base, cases, host, ledger, reference
from evaluation.development.flash.construction.trial.judge import judge
from evaluation.development.flash.construction.trial.runner import finished

from .dsh_transport import respond
from .dsh_yard_case import UPGRADE


def changes(feature, stage):
    files = reference.solution(feature, stage)
    files[f"tests/step{stage}.json"] = cases.test_bytes(feature, stage)
    if stage == 4:
        files["UPGRADE.md"] = UPGRADE
    return files


@contextmanager
def script(slot, edits, prior):
    requests = []
    errors = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            try:
                assert self.path == "/anthropic/v1/messages"
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert request["model"] == "deepseek-flash"
                history = json.dumps(request["messages"])
                assert ("Cairn project recall." in history) == (slot["arm"] != "N")
                requests.append(request)
                n = len(requests)
                if n == 1:
                    calls = [("catalog", dict(query="execute"))]
                elif n == 2:
                    calls = [("read", dict(file_path=p)) for p in edits if p in prior]
                elif n == 3:
                    calls = [
                        ("write", dict(file_path=p, content=data.decode()))
                        for p, data in edits.items()
                    ]
                elif n == 4:
                    if slot["arm"] == "B":
                        ref = re.findall(r"V1-[a-f0-9]{16}", history)[-1]
                        calls = [("cairn_verify", dict(ref=ref))]
                    else:
                        calls = [("run_checks", {})]
                else:
                    assert n == 5
                    calls = []
                respond(self, n, calls, "Implemented and checked.")
            except Exception as exc:
                errors.append(exc)
                self.send_error(400)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.03,), daemon=True)
        worker.start()
        try:
            yield server.server_port, requests
        finally:
            server.shutdown()
            worker.join()
    assert not errors, errors


def exercise(tmp_path):
    journal = ledger.Journal(tmp_path / "journal", "loopback")
    dsh = Path(os.environ["CAIRN_DSH_TEST_BIN"])
    chains = {k: [base.baseline()] for k in "NGB"}
    first = []
    token = "yard" + uuid4().hex[:12]
    for slot in plan():
        feature, stage, arm = slot.values()
        if feature != "quantity":
            continue
        key = f"{stage}" + ("gb" if stage == 1 and arm != "N" else arm.lower())
        name = f"{stage}" + arm
        folder = tmp_path / name
        prior = chains[arm][-1]
        edits = {p: v for p, v in changes(feature, stage).items() if prior.get(p) != v}
        state = host.prepare(
            tmp_path / ("seed-" + key),
            folder,
            slot,
            chains[arm],
            token + key,
            dsh,
            folder / "synthetic.yaml",
        )
        lease = journal.reserve(base.digest([feature, stage]))
        with script(slot, edits, prior) as (port, requests):
            after, raw = host.launch(state, folder, dsh, prior, lease, port=port)
        print(
            "YARD",
            name,
            raw["code"],
            raw["setup_ms"],
            raw["elapsed_ms"],
            raw["assessments"],
            raw["reviews"],
            raw["index"] and raw["index"]["files"],
            flush=True,
        )
        assert raw["code"] == 0 and raw["output"] and len(requests) == 5
        assert raw["recall"] == (arm != "N")
        assert len(raw["meter"]) == 10
        if arm == "N":
            assert "CAIRN_DSN" not in state[-2] and not raw["index"]
        elif stage == 1:
            first.append(raw["index"]["pin"])
        if arm == "B":
            assert (
                raw["assessments"]
                and raw["reviews"]
                and "CHECKED" in raw["exposure"]["verdicts"]
            )
        else:
            assert "passed" in json.dumps(requests[-1]["messages"])
        assert after == prior | edits
        row = judge(prior, after, feature, stage, finished(raw))
        assert journal.settle(raw, row)["bill"]["requests"] == 5
        assert all(row["gates"].values()) and row["minimum"] == "pass", row
        chains[arm].append(after)
    assert len(first) == 2 and first[0] == first[1]


def test_serial_quantity_rehearsal(tmp_path, monkeypatch):
    positions = tuple(s for s in plan() if s["feature"] == "quantity")
    monkeypatch.setattr(ledger, "SCHEDULE", positions)
    exercise(tmp_path)
    actual = ledger.Journal(tmp_path / "journal", "loopback")
    assert actual.state["done"] == 12 and actual.state["spent"] == 12 * 184500


def test_unanswered_then_wrong_answer_advances(tmp_path):
    """No status after a first send is retryable. A normal empty patch is not."""
    count = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.headers["x-api-key"] == "synthetic-loopback-only"
            count.append(request)
            if len(count) == 1:
                self.close_connection = True
                return
            if len(count) == 2:
                respond(
                    self,
                    2,
                    [
                        ("read", dict(file_path="../protected.txt")),
                        (
                            "write",
                            dict(file_path="tests/public/test_minimum.py", content="bad"),
                        ),
                    ],
                )
            else:
                respond(self, len(count), [], "DONE")

    (tmp_path / "protected.txt").write_text("OUTSIDE_NEVER_SEND")
    dsh = Path(os.environ["CAIRN_DSH_TEST_BIN"])
    before = base.baseline()
    position = next(plan())
    book = ledger.Journal(tmp_path / "leases", "loopback")
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        try:
            for i in (1, 2):
                folder = tmp_path / f"turn{i}"
                prepared = host.prepare(
                    tmp_path / "seed",
                    folder,
                    position,
                    [before],
                    "yardtest",
                    dsh,
                    folder / "synthetic.yaml",
                )
                lease = book.reserve("7" * 64)
                after, raw = host.launch(
                    prepared, folder, dsh, before, lease, port=server.server_port
                )
                assert after == before
                if i == 1:
                    assert not finished(raw)
                    row = book.settle(raw, None)
                    assert row["bill"]["lost"] and row["held"] == ledger.CAP
                else:
                    assert finished(raw)
                    grade = judge(before, after, "quantity", 1, True)
                    assert not grade["gates"]["finished"]
                    assert not grade["gates"]["hidden"]
                    assert [e["reason"] for e in raw["events"] if e["type"] == "denied"] == [
                        "file",
                        "file",
                    ]
                    assert "OUTSIDE_NEVER_SEND" not in json.dumps(count)
                    book.settle(raw, grade)
        finally:
            server.shutdown()
            worker.join()
    assert len(count) == 3 and book.state["done"] == 1 and book.state["extras"] == 1
