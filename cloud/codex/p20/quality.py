"""Recover the exact set of scored public cases. Never read task labels from the client."""

import csv
import itertools
from hashlib import sha256
from pathlib import Path

from cloud.codex.p18 import quality as history
from cloud.codex.p18.questions import LIMIT, cases
from cloud.codex.p18.tasks.catalogue import PROJECT, require

HERE = Path(__file__).resolve().parent
OPENING = "f10722bb8c346cb93c3e7961b3a9979113f584b2f3d0d2abe7b676d6be59dea7"


def opening():
    raw = (HERE / "opening.tsv").read_bytes()
    require(sha256(raw).hexdigest() == OPENING, "Opening set changed")
    rows = dict(enumerate(csv.DictReader(raw.decode().splitlines(), delimiter="\t"), 1))
    require(
        [(r["application"], r["answer"], r["language"]) for r in rows.values()]
        == [(app, a, lang) for app in PROJECT for a in "10" for lang in ("zh", "en", "mixed")]
        and len({r["question"] for r in rows.values()}) == 36,
        "Incomplete coverage",
    )
    return rows


def scores(root=HERE):
    """Require both budgets and a comparable pair for every observation."""
    require(__debug__, "Assertions required")
    result = {}
    for group, labels, methods in (
        ("opening", opening(), ("guided", "handoff")),
        ("regression", cases(), ("handoff",)),
    ):
        data = {}
        with (root / f"{group}.csv").open(encoding="ascii", newline="") as handle:
            rows = csv.reader(handle, strict=True)
            require(next(rows) == history.HEADER, "Wrong header")
            for row in rows:
                n, arm, method, *values = row
                key = int(n), arm, method
                require(
                    key[0] in labels
                    and key not in data
                    and arm in LIMIT
                    and method in methods
                    and all(str(int(x)) == x for x in [n, *values]),
                    "Unknown or repeated row",
                )
                rank, locator, count, size, by, other = numbers = tuple(map(int, values))
                require(
                    0 <= rank <= count <= 8
                    and 0 <= locator <= int(rank != 0)
                    and 0 <= other <= by < size <= LIMIT[arm]
                    and bool(count) == bool(by)
                    and bool(rank) == bool(by - other)
                    and bool(count > int(rank != 0)) == bool(other)
                    and (labels[key[0]].get("answer") != "0" or rank == 0),
                    "Impossible result",
                )
                data[key] = numbers
        require(
            set(data) == set(itertools.product(labels, LIMIT, methods)), "Incomplete matrix"
        )
        if group == "regression":
            data.update({k: v for k, v in history.validated().items() if k[2] == "guided"})
        result[group] = data
    return result


def summarize(data, ids, arm, method):
    summary = history.summary(data, ids, arm, method)
    for i in ids:
        r, _, count, *_ = data[i, arm, method]
        old = data[i, arm, "guided"]
        summary.update(
            wrong_first=int(count > 0 and r != 1),
            wrong_only=int(count > 0 and not r),
            empty_to_wrong=int(not old[2] and count > 0 and r != 1),
            gained=int(old[0] != 1 and r == 1),
            lost=int(old[0] == 1 and r != 1),
        )
    return summary


def report(root=HERE):
    result = scores(root)
    rows = opening()
    for name, group, labels in (
        ("positive", "opening", {n: r for n, r in rows.items() if r["answer"] == "1"}),
        ("negative", "opening", {n: r for n, r in rows.items() if r["answer"] == "0"}),
        ("regression", "regression", cases()),
    ):
        for arm, method, lang in itertools.product(
            LIMIT, ("guided", "handoff"), ("all", "zh", "en", "mixed")
        ):
            ids = [n for n, r in labels.items() if lang == "all" or r["language"] == lang]
            counts = summarize(result[group], ids, arm, method)
            print(name, arm, method, lang, *(f"{k}={v}" for k, v in counts.items()))


if __name__ == "__main__":
    report()
