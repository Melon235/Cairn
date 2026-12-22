"""Optional, one synthetic first turn. No project text. Real costs count in the shared ledger."""

import os
import sys

from host import Session
from meter import Meter
from runtime import W, read

if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] != ["--live-synthetic"] or not __debug__:
        sys.exit("Opt in with --live-synthetic, after offline validation and authorization.")
    previous = read(W / "meter.json") if (W / "meter.json").exists() else []
    if previous and (
        len(previous) != 1
        or not previous[0].get("failure")
        or previous[0].get("completed")
        or previous[0].get("status")
    ):
        sys.exit("Smoke already attempted")
    slot = "smoke-reconnect" if previous else "smoke"
    policy = {"calls": 2, "per_session": 1, "nano_usd": 70_000_000}
    met = Meter(slot, policy)
    s = Session(
        W / slot,
        None,
        False,
        "Reply exactly OK. Do not use any tool or inspect any files.",
        met,
    )
    result = s.execute(240)
    print("smoke", result, "meter", met.block, flush=True)
    assert (
        result["status"] == 0
        and result["final"]
        and met.count == 1
        and not result["tools"]
        and result["ok"]
    )
    ledger = read(W / "meter.json")
    assert (
        len(ledger) == len(previous) + 1
        and ledger[-1]["completed"]
        and ledger[-1]["status"] == 200
        and not met.block
    )
    print(ledger[-1])
