"""Run the preregistered order once. Never recreate or re-open a used session."""

import os
import sys

from freeze import identify, verify
from host import Session
from meter import Meter
from runtime import W, read, sha, stamp, tree, write


def run(frozen):
    ledger = read(W / "meter.json")
    assert ledger and ledger[0]["slot"] == "smoke"
    assert any(
        x["slot"].startswith("smoke") and x["completed"] and x.get("status") == 200
        for x in ledger
    )
    for job in frozen["order"]:
        slot, q, arm = job["slot"], job["q"], job["arm"]
        folder = W / "runs" / slot
        if folder.exists():
            verdict = read(folder / "finish.json")
            if verdict["state"] == "infrastructure":
                sys.exit("Unresolved infrastructure incident")
            continue
        assert identify() == frozen["files"] and not any(
            x["slot"] == slot for x in read(W / "meter.json")
        )
        meter = Meter(slot, frozen["policy"])
        case = frozen["tasks"][q]
        session = Session(folder, q, arm == "B", case["task"], meter)
        assert stamp(tree(session.repo)) == case["input"]
        print("start", job, flush=True)
        summary = session.execute(frozen["policy"]["timeout"])
        attempts = [x for x in read(W / "meter.json") if x["slot"] == slot]
        if meter.block == "CALL_CAP" and len(attempts) == frozen["policy"]["per_session"]:
            state = "step_limit"
        elif summary["status"] == 124:
            state = "time_limit"
        elif (
            meter.block
            or not attempts
            or not all(x["completed"] for x in attempts)
            or summary["fault_types"]
            or len(attempts) != summary["requests"]
            or not all(
                r["recalls"] == int(arm == "B") and r["exact"] == (arm == "B")
                for r in session.wire
            )
        ):
            state = "infrastructure"
        else:
            state = "sealed"
        verdict = {
            "state": state,
            "block": meter.block,
            "billed_requests": len(attempts),
            "seal": sha((folder / "session.json").read_bytes()),
        }
        write(folder / "finish.json", verdict)
        print("finish", slot, summary["status"], summary["seconds"], verdict, flush=True)
        if state == "infrastructure":
            sys.exit("Stop on incomplete evidence or service failure")


if __name__ == "__main__":
    if (
        not __debug__
        or len(sys.argv) != 3
        or sys.argv[1] != "--live-frozen"
        or sys.argv[2] != sha((W / "freeze.json").read_bytes())
    ):
        sys.exit("Require explicit --live-frozen SHA256 after confirming the local protocol.")
    os.umask(0o077)
    run(verify())
