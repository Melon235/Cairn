"""Recompute paired file and locator coverage from the detached, numeric-only observations."""

import csv
import itertools
import sys
from collections import Counter
from pathlib import Path

from .questions import LIMIT, cases

ROWS = Path(__file__).with_name("search.csv")
HEADER = "case,arm,method,rank,locator,facts,display_bytes,fact_bytes,other_bytes".split(",")
METHODS = ("plain", "terms", "guided")


def validated(path=ROWS):
    if not __debug__:
        raise RuntimeError("Checks required")
    questions = cases()
    data = {}
    with path.open(encoding="ascii", newline="") as f:
        rows = csv.reader(f, strict=True)
        assert next(rows) == HEADER
        for row in rows:
            assert len(row) == len(HEADER)
            n, arm, method, *rest = row
            values = tuple(map(int, rest))
            assert n == str(int(n)) and list(map(str, values)) == rest
            rank, locator, count, size, by, other = values
            key = int(n), arm, method
            assert key not in data and method in METHODS and arm in LIMIT
            assert 0 <= rank <= count <= 8 and 0 <= locator <= int(rank > 0)
            assert 0 <= other <= by < size <= LIMIT[arm]
            assert bool(count) == bool(by) and bool(rank) == bool(by - other)
            assert bool(count > int(rank > 0)) == bool(other)
            data[key] = values
    assert set(data) == set(itertools.product(questions, LIMIT, METHODS))
    return data


def summary(data, ids, arm, method):
    result = Counter()
    for i in ids:
        rank, locator, count, size, by, other = data[i, arm, method]
        result.update(
            n=1,
            first=int(rank == 1),
            top5=int(0 < rank <= 5),
            locator=locator,
            empty=int(not count),
            size=size,
            by=by,
            other=other,
        )
    return result


def pairs(data, ids, arm, limit):
    def success(i, method):
        return 0 < data[i, arm, method][0] <= limit

    return Counter((success(i, "terms"), success(i, "guided")) for i in ids)


def report():
    data = validated()
    rows = cases()
    groups = {"all": list(rows)}
    for key in ("split", "language", "project"):
        for value in sorted({r[key] for r in rows.values()}):
            groups[value] = [i for i, r in rows.items() if r[key] == value]
    for arm in LIMIT:
        for name, ids in groups.items():
            for method in METHODS:
                row = summary(data, ids, arm, method)
                print(arm, name, method, *[f"{k}={v}" for k, v in row.items()])
            for limit in (1, 5):
                counts = pairs(data, ids, arm, limit)
                print(
                    arm,
                    name,
                    f"top{limit}",
                    "both,+guided,+terms,neither",
                    *(
                        counts[k]
                        for k in ((True, True), (False, True), (True, False), (False, False))
                    ),
                )


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit(2)
    report()
