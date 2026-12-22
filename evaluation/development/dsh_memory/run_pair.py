"""Explicit four-slot run. Require the reviewed manifest, never repeat a used slot."""

import os
import sys
from pathlib import Path

from common import HERE, POLICY, W, guard, identity
from freeze_pair import manifest
from runtime import read, sha, stamp, tree, write
from session import load_module, make_session


def run(digest):
    frozen = read(W / "freeze.json")
    assert sha((W / "freeze.json").read_bytes()) == digest and frozen == manifest()
    assert (HERE / "frozen.json").read_bytes() == (W / "freeze.json").read_bytes()
    assert POLICY == frozen["policy"] and os.environ.get("CAIRN_LIVE_DSH_PAIR") == digest
    assert Path(os.environ["W"]).is_absolute()
    meter_module = load_module("meter")
    assert (
        meter_module.HOST == "api.deepseek.com"
        and meter_module.ROUTE == "/anthropic/v1/messages"
    )
    assert meter_module.MODEL == "deepseek-flash"
    cls, _ = make_session()
    allowed = set()
    for job in frozen["order"]:
        slot = job["slot"]
        arm = job["arm"]
        q = job["q"]
        case = frozen["tasks"][q]
        ledger = read(W / "meter.json")
        root = W / "runs" / slot
        assert all(row["slot"] in {j["slot"] for j in frozen["order"]} for row in ledger)
        assert identity() == frozen["files"]
        if root.exists():
            assert (root / "finish.json").exists(), "existing slot cannot be re-opened"
            finish = read(root / "finish.json")
            assert finish["state"] in {"sealed", "step_limit", "time_limit"}
            assert finish["seal"] == sha((root / "session.json").read_bytes())
            assert finish["billed_requests"] == sum(row["slot"] == slot for row in ledger)
            allowed.add(slot)
            continue
        assert all(row["slot"] in allowed for row in ledger)
        assert all(row["completed"] and row.get("status") == 200 for row in ledger)
        assert sha((W / "cases" / q / "expected.json").read_bytes()) == case["memory_sha256"]
        meter = meter_module.Meter(slot, POLICY)
        session = cls(root, q, arm, meter)
        assert session.task == case["task"] and stamp(tree(session.repo)) == case["input"]
        print("starting", slot, q, arm, flush=True)
        record = session.execute(POLICY["timeout"])
        used = [row for row in read(W / "meter.json") if row["slot"] == slot]
        if meter.block == "CALL_CAP" and len(used) == POLICY["per_session"]:
            state = "step_limit"
        elif record["status"] == 124:
            state = "time_limit"
        elif (
            meter.block
            or not used
            or record["fault_types"]
            or len(used) != record["requests"]
            or not all(
                r["completed"] and r.get("posted") and r.get("status") == 200 for r in used
            )
        ):
            state = "infrastructure"
        else:
            state = "sealed"
        verdict = dict(
            state=state,
            block=meter.block,
            billed_requests=len(used),
            seal=sha((root / "session.json").read_bytes()),
            trace_received=session.trace_received,
            evidence=stamp(
                {p.name: sha(p.read_bytes()) for p in root.iterdir() if p.is_file()}
            ),
        )
        write(root / "finish.json", verdict)
        print(
            "finished",
            slot,
            state,
            "status",
            record["status"],
            "seconds",
            record["seconds"],
            "trace",
            session.trace_received,
            "requests",
            len(used),
            "final",
            record["final"],
            "stop",
            used[-1].get("stop") if used else None,
            "block",
            meter.block,
            flush=True,
        )
        if state == "infrastructure":
            sys.exit("Incomplete infrastructure record. Do not repeat any paid slot.")
        allowed.add(slot)
    assert len(allowed) == 4


if __name__ == "__main__":
    guard()
    if len(sys.argv) != 3 or sys.argv[1] != "--live-frozen":
        sys.exit("Requires per-run authorization and --live-frozen SHA256.")
    run(sys.argv[2])
