"""Full 50-slot rehearsal. Fresh dummy credentials and a loopback transport only."""

import json
import os
import tempfile
from pathlib import Path

from evaluation.development.flash.pilot.amendment import Continuation, remaining_tasks
from evaluation.development.flash.pilot.billing import SLOTS, store
from evaluation.development.flash.pilot.host import launch, prepare, seed
from evaluation.development.flash.pilot.recount import RESULTS, load
from evaluation.development.flash.pilot.report import summarize
from evaluation.development.flash.pilot.run import diagnostics
from evaluation.development.flash.pilot.score import facts, score

from . import dsh_pilot_case


def test_scripted_continuation(tmp_path, monkeypatch):
    prefix = tmp_path / "prefix"
    prefix.mkdir(mode=0o700)
    meta = json.loads((RESULTS / "run.json").read_bytes())
    keys = ("candidate", "manifest", "protocol", "clearance", "transport", "unit")
    store(prefix / "run.json", {k: meta[k] for k in keys})
    for row in load():
        store(prefix / (row["slot"] + ".json"), row)
    ledger = Continuation(prefix)
    answer = dsh_pilot_case.answer

    def control(q, arm, n, payload):
        # Both arms give an unsupported YES and claim a repair with no edit. Fail all
        # four sessions, preserve their costs and continue to P36 in the same order.
        if q.id in {"P12", "P19"}:
            return [], json.dumps(dict(answer=q.case.expected, entry=q.case.path, cite=""))
        return answer(q, arm, n, payload)

    monkeypatch.setattr(dsh_pilot_case, "answer", control)
    dsh = Path(os.environ["CAIRN_DSH_TEST_BIN"])
    for q in remaining_tasks():
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="pilot-script-") as temp:
            root = Path(temp)
            pin = seed(root, q)
            for arm in q.order:
                slot = q.id + "-" + arm
                prepared = prepare(root, q, arm, pin, dsh)
                assert prepared[-1]["synthetic"]
                ledger.reserve(slot)
                with dsh_pilot_case.script(q, arm) as port:
                    result = launch(*prepared, dsh, q, port=port)
                ref = facts(root, q.case, result["source"])
                blind = score(q, result, ref)
                row = dict(slot=slot, head=result["head"], memory=result["memory"], **blind)
                ledger.settle(row, result["events"])
                info = diagnostics(slot, result)
                assert info["exit_ok"] and info["recalled"] and not ledger.stopped
                assert row["false_release"] == (q.id in {"P12", "P19"})
                assert row["strict"] != row["false_release"]
                assert slot == SLOTS[ledger.started - 1]
                print("script", slot, ledger.started, "strict", row["strict"], flush=True)
    rows = ledger.records()
    assert len(rows) == 72 and rows[:22] == load()
    assert not summarize(rows)["thresholds"]["Q01"]
    assert sum(r["false_release"] for r in rows[22:]) == 4
