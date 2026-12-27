"""Recompute all public synthetic charges and compare every rehearsal with its predecessor."""

import argparse
import csv
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
ATTEMPTS = "run,position,attempt,event,cumulative_simulated_nusd,elapsed_s".split(",")
PROOFS = (
    "run files manifest signer tip artifacts positions attempts arrivals settled losses "
    "peak_nusd cost_nusd strict minimum checked signed start claim begin dispatch receipt "
    "decision close indexes worker_restarts broker_restarts regraded seconds"
).split()
ARMS = "run,arm,attempts,delivered,recalls,checked".split(",")
BOUND = 10_000_000_000
# Frozen loopback fixtures only. Never use these prices to authorize a real request.
HOLD = 300 * 1_048_576 + 1200 * 393_216
LOSSES = {1, 7, 20, 37, 57, 72}
INTERRUPTIONS = {
    "checkpoint": (3, 21, 38, 55),
    "grade": (6, 25, 43, 59),
    "decision": (10, 29, 47, 64),
    "draft": (14, 32, 50, 68),
    "closed": (18, 36, 54, 72),
}
RUNS = ("1", "2", "3")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def table(path, fields):
    require(
        path.resolve() == path and path.is_file() and path.stat().st_nlink == 1,
        "Irregular table",
    )
    with path.open(encoding="ascii", newline="") as f:
        rows = list(csv.reader(f, strict=True))
    require(
        rows and rows[0] == fields and all(len(row) == len(fields) for row in rows),
        "Invalid columns",
    )
    return [dict(zip(fields, r, strict=True)) for r in rows[1:]]


def clock(value):
    require(re.fullmatch(r"(0|[1-9][0-9]{0,6})\.[0-9]{1,2}", value), "Bad elapsed time")
    return Decimal(value)


def baseline():
    """Build the exact ordered attempts from the disclosed scenario, down to each send."""
    interruptions = {slot: name for name, slots in INTERRUPTIONS.items() for slot in slots}
    require(
        len(interruptions) == 20 and len(LOSSES) == 6 and 38 not in LOSSES, "Invalid scenario"
    )
    spent = peak = settled = 0
    trace = []
    for pos in range(1, 73):
        for missing in [True, False] if pos in LOSSES else [False]:
            cost = 0
            for request in range(1, 2 if missing else 6):
                peak = max(peak, spent + cost + HOLD)
                require(peak <= BOUND, "Simulated limit exceeded")
                if missing:
                    cost = HOLD
                else:
                    # The loopback worker reports 100+n input and 5 output for each reply.
                    cost += (100 + request) * 300 + 5 * 1200
                    settled += 1
            spent += cost
            event = "loss" if missing else interruptions.get(pos, "normal")
            trace.append([str(pos), str(len(trace) + 1), event, str(spent)])
    require(len(trace) == 78 and settled == 360, "Send count")
    return trace, spent, peak


def verify_matrix(path=HERE / "recovery.csv"):
    fields = ["event", "cut", "arrivals", "after_restart"]
    rows = table(path, fields)
    expected = set()
    for event in ("begin", "dispatch", "receipt", "decision", "close"):
        for cut in ("intent", "signed", "copied", "confirmed"):
            outcome = (
                "STOPPED"
                if cut == "intent"
                else "CLOSED"
                if event in {"decision", "close"}
                else "FROZEN"
            )
            expected.add(
                (event, cut, str(int(event in {"receipt", "decision", "close"})), outcome)
            )
    require(
        len(rows) == 20 and {tuple(r.values()) for r in rows} == expected,
        "Recovery matrix differs",
    )
    return Counter(r["after_restart"] for r in rows)


def verify(here=HERE, *, current=False):
    trace, spent, peak = baseline()
    reference = table(
        HERE.parent / "p17/stress.csv",
        [*ATTEMPTS[1:5], "p16_cumulative_seconds", "p17_cumulative_seconds"],
    )
    require(
        [[r[k] for k in ATTEMPTS[1:5]] for r in reference] == trace, "Prior schedule differs"
    )
    records = table(here / "stress.csv", ATTEMPTS)
    proofs = table(here / "series.csv", PROOFS)
    arms = table(here / "arms.csv", ARMS)
    require(
        len(records) == 234
        and [p["run"] for p in proofs] == list(RUNS)
        and len(arms) == 9
        and [(a["run"], a["arm"]) for a in arms] == [(r, a) for r in RUNS for a in "NGB"],
        "Incomplete series",
    )
    for key in ("manifest", "signer", "tip", "artifacts"):
        values = [p[key] for p in proofs]
        require(
            all(re.fullmatch("[0-9a-f]{64}", v) for v in values)
            and len(set(values)) == (3 if key in ("signer", "tip") else 1),
            "Missing independent runs or changed artifacts",
        )
    require(
        len({p["files"] for p in proofs}) == 1
        and re.fullmatch("[1-9][0-9]*", proofs[0]["files"]),
        "Source inventory changed",
    )
    if current:
        from .recovery import digest, sources

        tree = sources()
        require(
            proofs[0]["files"] == str(len(tree)) and proofs[0]["manifest"] == digest(tree),
            "Different source tree. Check out the exact checkpoint for live comparison.",
        )
    for i, p in enumerate(proofs):
        elapsed = Decimal(0)
        for j, expected in enumerate(trace):
            event = records[i * 78 + j]
            require([event[k] for k in ATTEMPTS[:-1]] == [p["run"], *expected], "Attempt drift")
            seconds = clock(event["elapsed_s"])
            require(seconds > elapsed, "Clock order")
            elapsed = seconds
        require(clock(p["seconds"]) + Decimal("0.05") >= elapsed, "Incomplete run")
        expected_counts = dict(
            positions=72,
            attempts=78,
            arrivals=366,
            settled=360,
            losses=6,
            peak_nusd=peak,
            cost_nusd=spent,
            strict=72,
            minimum=72,
            checked=24,
            signed=1142,
            start=1,
            claim=175,
            begin=78,
            dispatch=366,
            receipt=366,
            decision=78,
            close=78,
            indexes=42,
            worker_restarts=3,
            broker_restarts=3,
            regraded=72,
        )
        require(all(p[k] == str(v) for k, v in expected_counts.items()), "Rehearsal counts")
        require(
            sum(
                int(p[k])
                for k in ("start", "claim", "begin", "dispatch", "receipt", "decision", "close")
            )
            == int(p["signed"]),
            "Witness totals",
        )
    for row in arms:
        arm = row["arm"]
        require(
            [row[key] for key in ARMS[2:]]
            == ["26", "24", "0" if arm == "N" else "24", "24" if arm == "B" else "0"],
            "Client arms",
        )
    return dict(
        runs=len(proofs),
        positions=sum(int(p["positions"]) for p in proofs),
        attempts=len(records),
        peak_per_run_nusd=peak,
        simulated_per_run_nusd=spent,
        independently_regraded=sum(int(p["regraded"]) for p in proofs),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--current", action="store_true")
    options = parser.parse_args()
    print("RECOVERY", dict(verify_matrix()))
    print("SERIES", verify(current=options.current))
