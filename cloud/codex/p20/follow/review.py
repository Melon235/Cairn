"""Recount the correction study from its public numeric tables."""

import csv
import re
from collections import Counter
from pathlib import Path

from cloud.codex.p20 import blind_report, confirm
from cloud.codex.p20.selection import MODULES, require

ROOT = Path(__file__).resolve().parent
METHODS = ("guided", "handoff", "report")
FIELDS = blind_report.FIELDS
HEADER = [
    "n",
    "project",
    "files",
    "in_scope",
    "status",
    "before",
    "after",
    "arrivals",
    *(f"{m}_{k}" for m in METHODS for k in FIELDS),
    "seal",
]
ROUTES = {"MATCH", "SYMBOL", "DIRECT", "AMBIGUOUS", "ABSENT"}
STATES = {
    "OK",
    "QUESTION",
    "INDEX",
    "GUIDED",
    "HANDOFF",
    "REPORT",
    "CLIENT",
    "SNAPSHOT",
    "BLOCKED",
    "WORKER",
}


def load(mode, root=ROOT):
    require(mode in ("contrast", "narratives"), "Unknown sample")
    old = blind_report.ranks(blind_report.ROOT / "rank.csv") if mode == "contrast" else None
    groups = MODULES if old else tuple(confirm.ROOTS)
    with (root / (mode + ".csv")).open(encoding="ascii", newline="") as handle:
        source = csv.reader(handle, strict=True)
        require(next(source) == HEADER, "Wrong columns")
        rows = [dict(zip(HEADER, values, strict=True)) for values in source]
    require(len(rows) == 24, "Incomplete sample")
    seen = set()
    for i, r in enumerate(rows):
        require(
            r["n"] == str(i + 1) and r["project"] == groups[i // 4] and r["status"] in STATES,
            "Unexpected row",
        )
        require(
            re.fullmatch("[a-f0-9]{64}", r["seal"]) and r["seal"] not in seen, "Invalid chain"
        )
        seen.add(r["seal"])
        files = blind_report.integer(r["files"], 1, 4096)
        scope = blind_report.integer(r["in_scope"], 0, 1)
        arrivals = blind_report.integer(r["arrivals"], 0, 2)
        require(
            r["before"] in ROUTES | {""} and r["after"] in ROUTES | {"REPORT", ""},
            "Unrecognized decision",
        )
        for method in METHODS:
            values = [r[method + "_" + k] for k in FIELDS]
            if r["status"] != "OK":
                require(values == ["0", "", "", ""], "Failed cases cannot be hits")
                continue
            rank, count, size, other = [blind_report.integer(v, 0, 3672) for v in values]
            require(
                rank <= count <= min(files, 8)
                and (scope or not rank)
                and other < size
                and bool(other) == (count > int(bool(rank))),
                "Impossible result",
            )
        if r["status"] == "OK":
            shown = r["report_count"] != "0"
            require(
                r["before"]
                and r["after"]
                and arrivals == 1 + shown
                and shown == (r["after"] not in {"ABSENT", "AMBIGUOUS"}),
                "Client mismatch",
            )
            if old is not None:
                require(
                    scope
                    and old[i]["route"] == r["before"]
                    and old[i]["files"] == r["files"]
                    and all(
                        r[m + "_" + k] == old[i][m + "_" + k]
                        for m in METHODS[:2]
                        for k in FIELDS
                    ),
                    "Replaced baseline",
                )
    return rows


def stats(rows, method):
    require(method in METHODS, "Invalid method")
    live = [r for r in rows if r["status"] == "OK"]
    ranks = [int(r[method + "_rank"]) for r in live]
    empty = sum(r[method + "_count"] == "0" for r in live)
    return dict(
        first=ranks.count(1),
        five=sum(1 <= i <= 5 for i in ranks),
        miss=ranks.count(0) - empty,
        empty=empty,
        failed=len(rows) - len(live),
        other=sum(int(r[method + "_other"]) for r in live),
    )


def verdict(rows, against):
    require(len(rows) == 24 and against in METHODS[:2], "Invalid comparison")
    old, new = stats(rows, against), stats(rows, "report")
    no_regression = all(new[k] >= old[k] for k in ("first", "five"))
    improvement = any(new[k] > old[k] for k in ("first", "five"))
    return not new["failed"] and new["miss"] <= old["miss"] and no_regression and improvement


def review(mode):
    rows = load(mode)
    for group in [None, *dict.fromkeys(r["project"] for r in rows)]:
        selected = [r for r in rows if group is None or r["project"] == group]
        print(mode, group or "all", *(stats(selected, m) for m in METHODS))
    print("route", dict(Counter(r["after"] for r in rows)))
    print("status", dict(Counter(r["status"] for r in rows)))
    print("messages", sum(int(r["arrivals"]) for r in rows))
    for ref in METHODS[:2]:
        print("evaluation", ref, verdict(rows, ref))
        for ceiling in (1, 5):
            print(
                "pairs",
                ref,
                ceiling,
                dict(
                    Counter(
                        tuple(0 < int(r[m + "_rank"]) <= ceiling for m in (ref, "report"))
                        for r in rows
                    )
                ),
            )


if __name__ == "__main__":
    for sample in ("contrast", "narratives"):
        review(sample)
