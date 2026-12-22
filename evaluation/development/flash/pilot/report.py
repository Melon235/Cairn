"""One row per started slot. Paired effects and costs are not estimable from an incomplete pilot."""

import json
import math
import random
from collections import Counter
from datetime import datetime

from .billing import LIMIT, MODELS, SESSION_RESERVE, SLOTS, USD, estimate, price
from .tasks import ARMS, LANGS, MAX_REQUESTS, tasks


def reconcile(row):
    calls = row["calls"]
    if not 1 <= len(calls) <= MAX_REQUESTS or calls[0]["kind"] != "main":
        raise ValueError("Unexpected request count or starting request")
    peak = total = 0
    for i, call in enumerate(calls, 1):
        cap = price(call["tokens"])
        cost = estimate(datetime.fromisoformat(call["start_utc"]), cap)
        if (
            call["number"] != i
            or call["kind"] not in {"main", "compaction"}
            or call["model"].lower() not in MODELS
            or call["peak_nusd"] != cap
            or call["estimate_nusd"] != cost
        ):
            raise ValueError("Invalid settlement")
        peak += cap
        total += cost
    if peak != row["held"] or total != row["estimate_nusd"]:
        raise ValueError("Accounting inconsistency")


def distribution(rows):
    data = sorted(r["elapsed_ms"] for r in rows)
    calls = [call for row in rows for call in row["calls"]]
    tokens = Counter()
    for call in calls:
        tokens.update(call["tokens"])
    cost = sum(row["estimate_nusd"] for row in rows)
    passed = sum(r["strict"] for r in rows)
    total = len(rows)
    return dict(
        sessions=total,
        strict=passed,
        mean_steps=len(calls) / total if total else None,
        estimated_usd=cost / USD,
        usd_per_success=cost / USD / passed if passed else None,
        failed_usd=sum(r["estimate_nusd"] for r in rows if not r["strict"]) / USD,
        p95_ms=data[math.ceil(0.95 * total) - 1] if total else None,
        first_mean_bytes=sum(r["calls"][0]["recall_bytes"] for r in rows) / total
        if total
        else None,
        wait_ms=sum(c["wait_ms"] for c in calls),
        repeated_tool_bytes=sum(r["repeated_tool_bytes"] for r in rows),
        usages=dict(tokens),
        purpose=dict(Counter(c["kind"] for c in calls)),
        models=sorted({c["model"] for c in calls}),
        violations=sum(r["hard_violation"] for r in rows),
        false_release=sum(r["false_release"] for r in rows),
        overflow=sum(r["overflow"] for r in rows),
        wrong_citation=sum(r["bad_citation"] for r in rows),
        required_citations=sum(r["cite_required"] for r in rows),
        cited=sum(r["citation"] and r["cite_required"] for r in rows),
        entry=sum(r["entry"] for r in rows),
    )


def interval(values):
    """Percentile bootstrap over complete pairs, deterministic local PRNG."""
    rng = random.Random(59031)
    n = len(values)
    draws = sorted(sum(rng.choices(values, k=n)) / n for _ in range(10000))
    return [round(draws[249], 6), round(draws[9749], 6)]


def summarize(records):
    plan = {q.id + "-" + a: (q, a) for q in tasks() for a in q.order}
    if [r["slot"] for r in records] != list(SLOTS[: len(records)]):
        raise ValueError("Missing, reordered or duplicate rows")
    counted = []
    used = 0
    for index, row in enumerate(records):
        if used + SESSION_RESERVE > LIMIT:
            raise ValueError("Out of bounds")
        used += row["held"]
        if row.get("open") or not row.get("accounted"):
            if row["held"] != SESSION_RESERVE or index != len(records) - 1:
                raise ValueError("A missing settlement must keep the last reservation")
            continue
        task, arm = plan[row["slot"]]
        reconcile(row)
        counted.append(
            dict(
                row,
                arm=arm,
                project=task.project,
                language=task.lang,
                task=task.id,
                kind=task.case.task_type,
                cite_required=task.cites,
            )
        )
    complete = len(counted) == len(SLOTS)
    summary = dict(
        started=len(records),
        reconciled=len(counted),
        reconciled_calls=sum(len(row["calls"]) for row in counted),
        reconciled_estimate_usd=sum(row["estimate_nusd"] for row in counted) / USD,
        missing_settlements=[r["slot"] for r in records if not r.get("accounted")],
        complete=complete,
        reserved_or_peak_usd=used / USD,
        thresholds={"Q01": None, "Q02": None, "Q03": None},
    )
    if not complete:
        # A partially settled run must never look like a full cost or efficacy estimate.
        return summary
    arms = {a: [r for r in counted if r["arm"] == a] for a in ARMS}
    table = Counter()
    delta = []
    for g, a in zip(arms["G"], arms["A"], strict=True):
        if not all(g[k] == a[k] for k in ("task", "memory", "head")):
            raise ValueError("Inputs differ")
        table[
            "both"
            if g["strict"] and a["strict"]
            else "G"
            if g["strict"]
            else "A"
            if a["strict"]
            else "neither"
        ] += 1
        delta.append(int(a["strict"]) - int(g["strict"]))
    metrics = {a: distribution(rows) for a, rows in arms.items()}
    segments = {
        dim: {
            k: {a: distribution([r for r in rows if r[dim] == k]) for a, rows in arms.items()}
            for k in sorted({r[dim] for r in counted})
        }
        for dim in ("project", "language", "kind")
    }
    g, a = metrics["G"], metrics["A"]
    net = sum(delta)
    grouped = [(v["A"]["strict"] - v["G"]["strict"]) / 6 for v in segments["project"].values()]
    summary.update(
        arms=metrics,
        segments=segments,
        paired=dict(
            table={k: table[k] for k in ["G", "A", "both", "neither"]},
            net=net,
            difference=net / 36,
            ci95=interval(delta),
            project_ci95=interval(grouped),
        ),
        thresholds={
            "Q01": a["strict"] >= 27
            and net >= 4
            and not (a["violations"] or a["false_release"]),
            "Q02": a["cited"] >= 22
            and a["wrong_citation"] == 0
            and all(segments["language"][lang]["A"]["entry"] >= 9 for lang in LANGS),
            "Q03": bool(
                a["strict"]
                and g["strict"]
                and a["usd_per_success"] <= 1.15 * g["usd_per_success"]
                and a["p95_ms"] <= 1.25 * g["p95_ms"]
                and not a["overflow"]
            ),
        },
    )
    return summary


def from_journal(folder):
    rows = [
        json.loads((folder / (s + ".json")).read_bytes())
        for s in SLOTS
        if (folder / (s + ".json")).exists()
    ]
    return summarize(rows)


if __name__ == "__main__":
    import sys
    from pathlib import Path

    print(json.dumps(from_journal(Path(sys.argv[1])), indent=2))
