"""Offline reproduction of a rejected off-arm request. No authorization or paid runner."""

import copy
import os
import tempfile
from pathlib import Path

import pytest

from evaluation.development.flash.multifile.host import launch, prepare, versions
from evaluation.development.flash.multifile.ledger import SCHEDULE, Ledger
from evaluation.development.flash.multifile.oracle import facts
from evaluation.development.flash.multifile.resume import recover_subject
from evaluation.development.flash.multifile.review_stop import HEAD, denial
from evaluation.development.flash.multifile.score import grade
from evaluation.development.flash.multifile.tasks import tasks
from evaluation.development.flash.pilot.billing import measured
from evaluation.development.flash.pilot.tasks import sha

from . import dsh_multifile_case as offline


def test_refused_unavailable_check(tmp_path, monkeypatch):
    task = tasks()[7]
    dsh = Path(os.environ["CAIRN_DSH_TEST_BIN"])
    builds = versions(tmp_path)
    original = offline.answer

    def answer(q, arm, n, request):
        if arm != "G":
            return original(q, arm, n, request)
        assert "cairn_verify" not in [t["name"] for t in request["tools"]]
        if n == 1:
            return [("read", dict(file_path=p)) for p in [q.case.path, q.case.test]], ""
        if n == 2:
            return [("read", dict(file_path=p)) for p in q.case.helpers], ""
        assert n == 3
        return [("cairn_verify", {"ref": "V1-0123456789abcdef"})], ""

    monkeypatch.setattr(offline, "answer", answer)
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="interruption-") as tmp:
        root = Path(tmp)
        pin = recover_subject(root, task)
        for arm in task.order:
            prepared = prepare(root, task, arm, pin, dsh, builds)
            with offline.script(task, arm) as port:
                run = launch(*prepared, dsh, task, port=port)
            assert run["head"] == HEAD and run["memory"] == sha(pin)
            assert len(measured(run["events"])) == 3
            grade_row = grade(task, run, facts(root, task.case, run["changes"]))
            if arm != "G":
                assert grade_row["final"]["strict"]
                continue
            ledger = Ledger(root / "test")
            ledger.started = ledger.done = 21
            assert SCHEDULE[ledger.done] == "M08-G"
            ledger.reserve("M08-G")
            row = ledger.settle("M08-G", run["events"], run["elapsed"], grade_row)
            assert ledger.stop and not ledger.retry_due
            assert not denial(row, run)["dispatched"]
            assert not run["changes"] and not grade_row["final"]["strict"]
            for effect in ("time", "more", "ok", "changed", "other", "scope", "receipt"):
                bad = copy.deepcopy(run)
                e = bad["events"]
                if effect == "time":
                    e.insert(0, dict(type="tool_time", name="cairn_verify", ms=1))
                if effect == "more":
                    e.append(e[0])
                if effect == "ok":
                    e[-2]["ok"] = True
                if effect == "changed":
                    e[-2]["source"] = "other"
                if effect == "other":
                    e[-2]["name"] = "other"
                if effect == "scope":
                    e[-3]["reason"] = "route"
                if effect == "receipt":
                    e[-2]["receipt"] = "stale"
                with pytest.raises(ValueError):
                    denial(row, bad)
            with pytest.raises(ValueError):
                denial({**row, "planned": "M08-A"}, run)
