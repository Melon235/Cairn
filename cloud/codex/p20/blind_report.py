"""Check the public evidence without opening the external dataset or private snapshots."""

import csv
import re
from collections import Counter
from pathlib import Path

from cloud.codex.p20.selection import MODULES, require

ROOT = Path(__file__).resolve().parent / "blind"
METHODS = ("guided", "handoff")
FIELDS = ("rank", "count", "bytes", "other")
SIDES = ("old", "fixed")
RANK = [
    "n",
    "module",
    "version",
    "path",
    "files",
    "status",
    "route",
    "arrivals",
    *(f"{m}_{k}" for m in METHODS for k in FIELDS),
    "seal",
]
CHECKS = [
    "n",
    "defects",
    "controls",
    "outcome",
    *(
        f"{m}_{k}"
        for m in SIDES
        for k in ("phase", "pass", "fail", "error", "control_pass", "extra")
    ),
]


def integer(value, low, high):
    require(
        re.fullmatch(r"0|[1-9]\d*", value, re.ASCII) and low <= int(value) <= high,
        "Invalid count",
    )
    return int(value)


def read(path, fields):
    with path.open("r", encoding="ascii", newline="") as source:
        rows = csv.reader(source, strict=True)
        require(next(rows) == fields, "Invalid columns")
        values = [dict(zip(fields, row, strict=True)) for row in rows]
    require([r["n"] for r in values] == [str(i) for i in range(1, 25)], "Incomplete sequence")
    return values


def ranks(path):
    rows = read(path, RANK)
    seen = set()
    for i, r in enumerate(rows):
        require(r["module"] == MODULES[i // 4] and r["status"] == "OK", "Invalid sample")
        require(
            r["route"] in {"ABSENT", "AMBIGUOUS", "MATCH", "DIRECT", "SYMBOL"}, "Invalid route"
        )
        require(
            re.fullmatch(r"[a-f0-9]{64}", r["seal"]) and r["seal"] not in seen,
            "Duplicate proof",
        )
        seen.add(r["seal"])
        integer(r["path"], 0, 1)
        size = integer(r["files"], 1, 1024)
        for m in METHODS:
            rank, count, payload, other = (integer(r[m + "_" + key], 0, 3672) for key in FIELDS)
            require(
                rank <= count <= min(8, size)
                and 0 <= other < payload
                and (other > 0) == (count > int(bool(rank))),
                "Impossible rank",
            )
        shown = bool(int(r["handoff_count"]))
        require(
            int(r["arrivals"]) == 1 + shown
            and shown == (r["route"] not in ("AMBIGUOUS", "ABSENT")),
            "Impossible client",
        )
    require(
        Counter(r["version"] for r in rows) == {"4.0": 6, "4.1": 5, "4.2": 4, "5.0": 9},
        "Wrong revisions",
    )
    require(
        sum(int(r["path"]) for r in rows) == 10 and sum(int(r["files"]) for r in rows) == 986,
        "Changed input stratum",
    )
    return rows


def checks(path):
    rows = read(path, CHECKS)
    for r in rows:
        require(
            r["old_phase"] == r["fixed_phase"] == "RAN",
            "Incomplete evidence",
        )
        n = integer(r["defects"], 1, 29)
        m = integer(r["controls"], 1, 2)
        for side in SIDES:
            require(
                r[side + "_extra"] == "0" and r[side + "_control_pass"] == str(m),
                "Invalid controls",
            )
            good, bad, err = (
                integer(r[side + "_" + k], 0, n) for k in ("pass", "fail", "error")
            )
            require(
                good + bad + err == n and (side != "fixed" or good == n),
                "Defect mismatch",
            )
        expected = "VERIFIED" if int(r["old_pass"]) == 0 else "NO_REPRODUCTION"
        require(r["outcome"] == expected, "Incorrect paired result")
    for k, n in (("defects", 29), ("controls", 48)):
        require(sum(int(r[k]) for r in rows) == n, "Label drift")
    return rows


def summary(rows):
    result = {}
    for m in METHODS:
        rank = [int(r[m + "_rank"]) for r in rows]
        empty = sum(r[m + "_count"] == "0" for r in rows)
        result[m] = dict(
            first=rank.count(1),
            five=sum(0 < v <= 5 for v in rank),
            any=len(rows) - rank.count(0),
            empty=empty,
            miss=rank.count(0) - empty,
            other=sum(int(r[m + "_other"]) for r in rows),
            payload=sum(int(r[m + "_bytes"]) for r in rows),
        )
    return result


def paired(rows, k):
    return Counter(tuple(0 < int(r[m + "_rank"]) <= k for m in METHODS) for r in rows)


def review():
    observations = ranks(ROOT / "rank.csv")
    validations = checks(ROOT / "checks.csv")
    print("all", summary(observations))
    print("checks", dict(Counter(x["outcome"] for x in validations)))
    for field in ("module", "path", "route"):
        for value in sorted({r[field] for r in observations}):
            group = [r for r in observations if r[field] == value]
            print(field, value, len(group), summary(group))
    print("first", dict(paired(observations, 1)), "top5", dict(paired(observations, 5)))
    print("client", sum(int(r["arrivals"]) for r in observations))
    print(
        "tests",
        {
            k: sum(int(r[k]) for r in validations)
            for k in ("defects", "controls", "old_fail", "old_error", "fixed_pass")
        },
    )


if __name__ == "__main__":
    review()
