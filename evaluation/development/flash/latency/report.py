"""Recompute the scripted per-turn latency comparison from metadata only."""

import argparse
import json
from math import ceil
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
CASES = {"definition": 2, "check": 3, "repair": 4}
STAGES = ("first_ms", "between_ms", "tail_ms")
ARMS = ("before", "after")


def read(log=None):
    if log:
        lines = [s.lstrip(".") for s in log.read_text().splitlines()]
        rows = [json.loads(s[8:]) for s in lines if s.startswith("LATENCY ")]
    else:
        rows = [json.loads(s) for s in (HERE / "runs.jsonl").read_text().splitlines()]
    expected = [
        (trial, case, arm)
        for trial in range(6)
        for i, case in enumerate(CASES)
        for arm in (ARMS if (trial + i) % 2 else ARMS[::-1])
    ]
    if [(x["trial"], x["case"], x["variant"]) for x in rows] != expected:
        raise ValueError("Missing, reordered or duplicated cold run")
    for row in rows:
        if (
            row["requests"] != CASES[row["case"]]
            or any(row[name] < 0 for name in STAGES)
            or abs(sum(row[name] for name in STAGES) - row["dsh_ms"]) > 1
        ):
            raise ValueError("Malformed timing")
        ops = [op for op, _ in row["ipc"]]
        if row["variant"] == "after":
            n = row["requests"]
            expected_ops = (
                ["plan"] * (n - 1) + ["probe"] * (n > 2) + ["plan", "seal", "confirm"]
            )
            if log and row.get("delivery_recheck") is True:
                expected_ops.insert(-1, "plan")
            if ops != expected_ops or any(ms < 0 for _, ms in row["ipc"]):
                raise ValueError("Wrong sequence")
        elif ops:
            raise ValueError("Unexpected instrumentation")
    return rows


def summary(rows):
    pairs = [[x for x in rows if x["variant"] == arm] for arm in ARMS]
    before, after = pairs
    difference = [a["dsh_ms"] - b["dsh_ms"] for a, b in zip(before, after, strict=True)]
    fields = [
        dict(
            median=median(x["dsh_ms"] for x in arm),
            p95=sorted(x["dsh_ms"] for x in arm)[ceil(len(arm) * 0.95) - 1],
            **{k: sum(x[k] for x in arm) for k in ("dsh_ms", *STAGES)},
        )
        for arm in pairs
    ]
    return dict(
        before=fields[0],
        after=fields[1],
        paired_saved_ms=median(difference),
        faster=sum(d > 0 for d in difference),
        saved_pct=round(100 * sum(difference) / fields[0]["dsh_ms"], 2),
    )


def report(rows):
    ops = [x["ipc"] for x in rows if x["variant"] == "after"]
    return {
        "all": summary(rows),
        **{k: summary([x for x in rows if x["case"] == k]) for k in CASES},
        "median_bridge_ms": {
            "initial": median(seq[0][1] for seq in ops),
            **{
                k: median(ms for seq in ops for op, ms in seq[1:] if op == k)
                for k in ("plan", "probe", "seal", "confirm")
            },
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", type=Path)
    parser.add_argument("--save", type=Path)
    args = parser.parse_args()
    data = read(args.log)
    if args.save:
        with args.save.open("x") as f:
            for row in data:
                print(json.dumps(row), file=f)
    print(json.dumps(report(data), indent=2))
