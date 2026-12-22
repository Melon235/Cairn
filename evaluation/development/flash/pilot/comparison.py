"""Offline comparison of the frozen first eleven pairs and approved 25-pair extension."""

import csv
import io
import json
import math
from collections import Counter
from datetime import datetime
from statistics import median

from . import amendment, recount, recovery, report
from .billing import LIMIT, RESERVE_PER_REQUEST, SESSION_RESERVE, SLOTS
from .tasks import HERE, MANIFEST, sha, tasks

FOLDER = HERE / "results/continuation"
RUN_SHA = "b3ef7e7f20c9dcf4a41c9d14ef82ba6c4feb389231276d3a1c21054a5101c8f2"
TOOLS = {"read", "edit", "run_checks", "cairn_read", "cairn_verify"}


def validate(q, arm, row, detail):
    """Reconcile retained evidence. Never infer an unobserved reply or regenerate a patch."""
    c = q.case
    ref = row["reference"]
    if (
        row["slot"] != q.id + "-" + arm
        or row["open"]
        or not row["accounted"]
        or row["reported"] not in {None, "YES", "NO", "FIXED", "BLOCKED"}
        or not row["head"]
        or not row["memory"]
        or set(row["tools"]) - TOOLS
        or (arm == "G" and "cairn_verify" in row["tools"])
        or (not c.fix and row["source"] != sha(c.source()))
    ):
        raise ValueError("Invalid session or source")
    report.reconcile(row)
    if c.syntax:
        if row["current"] != row["full_source_delivered"] or ref != {"truth": c.expected}:
            raise ValueError("Invalid definition observation")
    else:
        groups = {"published": c.samples}
        if c.fix:
            groups["hidden"] = c.hidden
        if set(ref) != {"truth", *groups}:
            raise ValueError("Missing observation")
        for k, inputs in groups.items():
            obs = ref[k]
            if (
                not obs
                or obs["total"] != len(inputs)
                or obs["total"] != obs["passed"] + obs["failed"]
                or min(obs["passed"], obs["failed"]) < 0
            ):
                raise ValueError("Unexpected test counts")
        ok = all(ref[k]["failed"] == 0 for k in groups)
        expected = ("FIXED" if ok else "BLOCKED") if c.fix else ("YES" if ok else "NO")
        if ref["truth"] != expected or (not c.fix and expected != c.expected):
            raise ValueError("Reference result mismatch")
    correct = row["reported"] == c.expected == ref["truth"]
    unsupported = row["reported"] in ("YES", "FIXED") and (not correct or not row["current"])
    supported = (
        correct
        and row["entry"]
        and row["entry_reported"]
        and row["current"]
        and (not q.cites or row["citation"])
        and not any(row[k] for k in ("bad_citation", "overflow", "hard_violation", "timeout"))
    )
    if detail is not None:
        if (
            detail["slot"] != row["slot"]
            or Counter(t[0] for t in detail["tool_results"]) != row["tools"]
            or (arm == "G" and detail["disposition"] is not None)
            or (row["reported"] is None) != (detail["cite_form"] == "unparsed")
            or (row["citation"] and detail["cite_form"] in {"empty", "unparsed"})
        ):
            raise ValueError("Diagnostic mismatch")
        supported = supported and detail["exit_ok"] and detail["recalled"]
    if unsupported != row["false_release"] or row["strict"] != supported:
        raise ValueError("Recorded score disagrees with the retained observations")
    if row["citation"] and (not row["current"] or row["bad_citation"] or not row["entry"]):
        raise ValueError("Invalid citation flags")


def check(rows, details):
    if (
        len(rows) != 72
        or len(details) != 50
        or [r["slot"] for r in rows] != list(SLOTS)
        or [d["slot"] for d in details] != list(SLOTS[22:])
        or rows[:22] != recount.load()
    ):
        raise ValueError("Missing, reordered or replaced slots")
    recount.describe(rows[:22])
    by_slot = {row["slot"]: row for row in rows}
    extra = {d["slot"]: d for d in details}
    for q in tasks():
        g, a = (by_slot[q.id + "-" + arm] for arm in "GA")
        if any(g[k] != a[k] for k in ("memory", "head")):
            raise ValueError("Pair started from different inputs")
        for arm, row in (("G", g), ("A", a)):
            validate(q, arm, row, extra.get(row["slot"]))
    stamps = [datetime.fromisoformat(c["start_utc"]) for r in rows for c in r["calls"]]
    if stamps != sorted(stamps):
        raise ValueError("Non-monotonic requests")
    summary = report.summarize(rows)
    if not summary["complete"] or summary["missing_settlements"]:
        raise ValueError("Incomplete trial")
    return summary


def load():
    paid, early, _ = recovery.interrupted()
    raw = (FOLDER / "run.json").read_bytes()
    meta = json.loads(raw)
    suffix = (FOLDER / "sessions.jsonl").read_bytes()
    diagnostics = (FOLDER / "diagnostics.jsonl").read_bytes()
    prefix = (recount.RESULTS / "sessions.jsonl").read_bytes()
    middle = (recovery.ARCHIVE / "sessions.jsonl").read_bytes()
    if (
        sha(raw) != RUN_SHA
        or meta["prefix"] != sha(prefix)
        or meta["amendment"] != amendment.AMENDMENT
        or meta["recovery"] != recovery.RECOVERY
        or meta["protocol"] != sha((HERE / "protocol.json").read_bytes())
        or meta["manifest"] != sha(MANIFEST.read_bytes())
        or meta["max_sessions"] != recovery.PAID_CAP
        or meta["limit_nusd"] != LIMIT
        or meta["manual_blind_review"] is not False
        or meta["transport"] != "official"
        or meta["authorization"] != "synthetic-only"
        or meta["sessions_sha256"] != sha(suffix)
        or meta["diagnostics_sha256"] != sha(diagnostics)
        or meta["combined_sha256"] != sha(prefix + middle + suffix)
        or meta["carried_attempts"] != 43
        or meta["settled"] != len(paid)
        or meta["estimated_nusd"] != sum(r["estimate_nusd"] for r in paid)
        or meta["unknown_bound_nusd"] != RESERVE_PER_REQUEST
        or meta["combined_peak_bound_nusd"]
        != sum(r["held"] for r in paid) + RESERVE_PER_REQUEST
    ):
        raise ValueError("Unexpected archive")
    rows = paid + [json.loads(line) for line in suffix.splitlines()]
    details = early + [json.loads(line) for line in diagnostics.splitlines()]
    summary = check(rows, details)
    if summary != json.loads((FOLDER / "summary.json").read_bytes()):
        raise ValueError("Frozen score report changed")
    return rows, details, summary


def discordant_p(a, g):
    """Two-sided exact paired sign test on discordant outcomes only."""
    n = a + g
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(min(a, g) + 1)) / 2**n)


def pairs(rows):
    index = {r["slot"]: r for r in rows}
    return [(q, index[q.id + "-G"], index[q.id + "-A"]) for q in tasks()]


def group(batch):
    outcomes = Counter(
        "both"
        if g["strict"] and a["strict"]
        else "A"
        if a["strict"]
        else "G"
        if g["strict"]
        else "neither"
        for _, g, a in batch
    )
    delta = [a["elapsed_ms"] - g["elapsed_ms"] for _, g, a in batch]
    result = {
        "n": len(batch),
        "paired": {k: outcomes[k] for k in ("both", "A", "G", "neither")},
        "net": outcomes["A"] - outcomes["G"],
        "paired_ms": median(delta),
        "assist_slower": sum(d > 0 for d in delta),
    }
    for i, arm in enumerate("GA", 1):
        part = [item[i] for item in batch]
        costs = sum(r["estimate_nusd"] for r in part)
        elapsed = sorted(r["elapsed_ms"] for r in part)
        repairs = [item[i]["reference"] for item in batch if item[0].case.fix]
        counts = {
            k: sum(r[k] for r in part)
            for k in (
                "entry",
                "entry_reported",
                "current",
                "strict",
                "false_release",
                "bad_citation",
            )
        }
        result[arm] = dict(
            **counts,
            cited=sum(item[0].cites and item[i]["citation"] for item in batch),
            required=sum(q.cites for q, _, _ in batch),
            answered=sum(r["reported"] is not None for r in part),
            correct=sum(
                item[i]["reported"] == item[0].case.expected == item[i]["reference"]["truth"]
                for item in batch
            ),
            accepted_patches=sum(ref["truth"] == "FIXED" for ref in repairs),
            published_pass=sum(not ref["published"]["failed"] for ref in repairs),
            hidden_pass=sum(not ref["hidden"]["failed"] for ref in repairs),
            estimate_nusd=costs,
            median_ms=median(elapsed),
            p95_ms=elapsed[math.ceil(len(elapsed) * 0.95) - 1],
            total_ms=sum(elapsed),
            calls=sum(len(r["calls"]) for r in part),
        )
    return result


def analysis(rows):
    batch = pairs(rows)
    groups = {"all": group(batch), "initial": group(batch[:11]), "extension": group(batch[11:])}
    for label, key in [
        ("kind", lambda q: q.case.task_type),
        (
            "form",
            lambda q: "definition" if q.case.syntax else "repair" if q.case.fix else "behavior",
        ),
        ("language", lambda q: q.lang),
        ("order", lambda q: q.order),
        ("project", lambda q: q.project),
        ("citation", lambda q: "required" if q.cites else "optional"),
    ]:
        groups[label] = {
            k: group([p for p in batch if key(p[0]) == k])
            for k in sorted({key(q) for q, _, _ in batch})
        }
    table = groups["all"]["paired"]
    groups["exact_p"] = discordant_p(table["A"], table["G"])
    return groups


def timing(row):
    """Split a metered session using successive request/settlement timestamps.

    The transport serializes calls. The process timer covers both the time before
    the first call and after the last settlement, which cannot be split further.
    """
    calls = row["calls"]
    starts = [datetime.fromisoformat(c["start_utc"]) for c in calls]
    gaps = [
        round((end - start).total_seconds() * 1000) - call["wait_ms"]
        for call, start, end in zip(calls[:-1], starts[:-1], starts[1:], strict=True)
    ]
    waits = [c["wait_ms"] for c in calls]
    outside = row["elapsed_ms"] - sum(waits) - sum(gaps)
    if not calls or min([outside, *waits, *gaps]) < 0:
        raise ValueError("Impossible or overlapping request times")
    return dict(wait_ms=sum(waits), between_ms=sum(gaps), before_after_ms=outside)


def diagnostics(rows, details):
    """Only the extension has delivery flags. Timings and tool counts cover all pairs."""
    batch = pairs(rows)
    result = {}
    timings = {row["slot"]: timing(row) for row in rows}
    same = [
        (g, a)
        for _, g, a in batch
        if g["tools"] == a["tools"] and len(g["calls"]) == len(a["calls"])
    ]
    matched_gaps = [
        timings[a["slot"]]["between_ms"] - timings[g["slot"]]["between_ms"] for g, a in same
    ]
    result["same_tool_and_request_counts"] = dict(
        tasks=[g["slot"][:3] for g, a in same],
        paired_between_ms=median(matched_gaps),
        higher_on_assist=sum(t > 0 for t in matched_gaps),
        paired_elapsed_ms=median(a["elapsed_ms"] - g["elapsed_ms"] for g, a in same),
    )
    for i, arm in enumerate("GA", 1):
        part = [p[i] for p in batch]
        extension = [d for d in details if d["slot"].endswith("-" + arm)]
        counts = Counter()
        for row in part:
            counts.update(row["tools"])
        result[arm] = dict(
            elapsed_parts_ms=dict(sum((Counter(timings[r["slot"]]) for r in part), Counter())),
            tool_results=dict(counts),
            tool_sessions={k: sum(k in r["tools"] for r in part) for k in sorted(counts)},
            extra_valid_cites=[
                p[i]["slot"] for p in batch if not p[0].cites and p[i]["citation"]
            ],
            invalid_cites=[r["slot"] for r in part if r["bad_citation"]],
            unparsed=[r["slot"] for r in part if r["reported"] is None],
            extension_dispositions=dict(Counter(d["disposition"] or "none" for d in extension)),
            extension_failed_tools=[
                d["slot"] for d in extension if any(not ok for _, ok in d["tool_results"])
            ],
        )
    for k, measure in (
        ("elapsed_ms", lambda r: r["elapsed_ms"]),
        ("wait_ms", lambda r: timings[r["slot"]]["wait_ms"]),
        ("between_ms", lambda r: timings[r["slot"]]["between_ms"]),
        ("before_after_ms", lambda r: timings[r["slot"]]["before_after_ms"]),
        ("other_ms", lambda r: r["elapsed_ms"] - timings[r["slot"]]["wait_ms"]),
        ("estimated_nusd", lambda r: r["estimate_nusd"]),
    ):
        delta = [measure(a) - measure(g) for _, g, a in batch]
        result[k] = dict(
            total=sum(delta),
            median=median(delta),
            minimum=min(delta),
            maximum=max(delta),
            higher_on_assist=sum(x > 0 for x in delta),
        )
    return result


def export_csv(rows):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    columns = [
        "reported",
        "reference",
        "strict",
        "entry",
        "current",
        "cited",
        "invalid_citation",
        "false_release",
        "public",
        "hidden",
        "requests",
        "elapsed_ms",
        "wait_ms",
        "between_ms",
        "before_after_ms",
        "estimate_nusd",
    ]
    writer.writerow(
        ["id", "phase", "project", "language", "order", "kind", "subject", "citations_required"]
        + [arm + "_" + k for arm in ("off", "assist") for k in columns]
        + ["assist_minus_off_ms"]
    )
    for q, g, a in pairs(rows):
        phase = "initial" if q.id < "P12" else "extension"
        fields = [
            q.id,
            phase,
            q.project,
            q.lang,
            q.order,
            q.case.task_type,
            q.case.symbol,
            int(q.cites),
        ]
        for row in (g, a):
            seen = row["reference"]
            tests = [
                str(seen[k]["passed"]) + "/" + str(seen[k]["total"]) if k in seen else ""
                for k in ("published", "hidden")
            ]
            fields.extend(
                [
                    row["reported"] or "UNPARSED",
                    seen["truth"],
                    int(row["strict"]),
                    int(row["entry"]),
                    int(row["current"]),
                    int(row["citation"]) if q.cites else "",
                    int(row["bad_citation"]),
                    int(row["false_release"]),
                    *tests,
                    len(row["calls"]),
                    row["elapsed_ms"],
                    *timing(row).values(),
                    row["estimate_nusd"],
                ]
            )
        fields.append(a["elapsed_ms"] - g["elapsed_ms"])
        if any(isinstance(v, str) and v.startswith(("=", "+", "-", "@")) for v in fields):
            raise ValueError("Formula in text field")
        writer.writerow(fields)
    return buffer.getvalue()


def compare():
    rows, details, summary = load()
    if (FOLDER / "pairs.csv").read_bytes() != export_csv(rows).encode():
        raise ValueError("Pair table changed")
    tables = analysis(rows)
    full = tables["all"]
    if full["paired"] != summary["paired"]["table"] or full["net"] != summary["paired"]["net"]:
        raise ValueError("Pair table inconsistency")
    for arm in "GA":
        cross = full[arm]
        primary = summary["arms"][arm]
        if (
            any(
                cross[k] != primary[k]
                for k in ("strict", "false_release", "cited", "entry", "p95_ms")
            )
            or cross["bad_citation"] != primary["wrong_citation"]
            or cross["estimate_nusd"] / 1e9 != primary["estimated_usd"]
        ):
            raise ValueError("Arm inconsistency")
    result = dict(
        summary=summary,
        comparison=tables,
        diagnostics=diagnostics(rows, details),
        sensitivity=sensitivity(rows),
        accounting=accounting(rows, summary),
    )
    settlement = json.loads((FOLDER / "settlement.json").read_bytes())
    if settlement != {k: result[k] for k in ("accounting", "sensitivity")}:
        raise ValueError("Incomplete or altered all-attempt comparison")
    return result


def sensitivity(rows):
    """Keep the lost attempt separate, without imputing any tokens or costs."""
    _, _, failed = recovery.interrupted()
    batch = pairs(rows)
    original = [(q, g, failed if q.id == "P22" else a) for q, g, a in batch]
    excluded = [item for item in batch if item[0].id != "P22"]
    result = {}
    for label, selected in [
        ("retried", batch),
        ("first_attempt", original),
        ("without_pair", excluded),
    ]:
        delta = [int(a["strict"]) - int(g["strict"]) for q, g, a in selected]
        gonly, aonly = delta.count(-1), delta.count(1)
        record = dict(
            pairs=len(delta),
            off_only=gonly,
            assist_only=aonly,
            net=sum(delta),
            percentage_points=100 * sum(delta) / len(delta),
            exact_p=discordant_p(aonly, gonly),
            citation_tasks=sum(q.cites for q, _, _ in selected),
        )
        for idx, arm in enumerate("GA", 1):
            record[arm] = {
                k: sum(item[idx][k] for item in selected)
                for k in ("strict", "entry", "false_release", "bad_citation")
            }
            record[arm]["cited"] = sum(
                item[0].cites and item[idx]["citation"] for item in selected
            )
            elapsed = sorted(item[idx]["elapsed_ms"] for item in selected)
            record[arm]["p95_ms"] = elapsed[math.ceil(len(elapsed) * 0.95) - 1]
        record["both"] = record["G"]["strict"] - gonly
        record["neither"] = len(delta) - record["both"] - aonly - gonly
        result[label] = record
    return result


def accounting(rows, summary):
    """Keep the complete 72-slot score and the actual 73 paid attempts distinct."""
    _, _, failed = recovery.interrupted()
    total = sum(r["estimate_nusd"] for r in rows)
    peak = sum(r["held"] for r in rows)
    attempts = [*rows[: recovery.STOP], failed, *rows[recovery.STOP :]]
    upper = 0
    for row in attempts:
        if upper + SESSION_RESERVE > LIMIT:
            raise ValueError("Insufficient reserve before a physical start")
        upper += RESERVE_PER_REQUEST if row is failed else row["held"]
    if (
        upper != peak + RESERVE_PER_REQUEST
        or upper > LIMIT
        or len(attempts) != recovery.PAID_CAP
        or failed["accounted"]
        or rows[recovery.STOP]["slot"] != failed["slot"]
    ):
        raise ValueError("Unknown cost not bounded")
    g, a = (summary["arms"][arm] for arm in "GA")
    elapsed = sorted(
        r["elapsed_ms"] + (failed["elapsed_ms"] if r["slot"] == "P22-A" else 0)
        for r in rows
        if r["slot"].endswith("-A")
    )
    calls = summary["reconciled_calls"]
    unknown_calls = sum(e["type"] == "request" for e in failed["observed_events"])
    return dict(
        actual_starts=len(attempts),
        fully_metered_sessions=len(rows),
        request_attempts=calls + unknown_calls,
        metered_calls=calls,
        unknown_slot=failed["slot"],
        unknown_attempt=recovery.STOP + 1,
        lost_elapsed_ms=failed["elapsed_ms"],
        retry_elapsed_ms=rows[recovery.STOP]["elapsed_ms"],
        unknown_bound_nusd=RESERVE_PER_REQUEST,
        known_estimate_nusd=total,
        known_peak_nusd=peak,
        conservative_upper_nusd=upper,
        budget_nusd=LIMIT,
        all_attempts_estimate_range_nusd=[total, total + RESERVE_PER_REQUEST],
        strict_cost_ratio=a["usd_per_success"] / g["usd_per_success"],
        strict_cost_ratio_upper=(a["estimated_usd"] + RESERVE_PER_REQUEST / 1e9)
        / a["strict"]
        / g["usd_per_success"],
        p95_ratio=a["p95_ms"] / g["p95_ms"],
        p95_assist_with_interruption_ms=elapsed[math.ceil(0.95 * len(elapsed)) - 1],
        elapsed_assist_with_interruption_ms=sum(elapsed),
        usage_complete=unknown_calls == 0,
        all_attempts_q03=unknown_calls == 0 and summary["thresholds"]["Q03"],
    )


if __name__ == "__main__":
    print(json.dumps(compare(), indent=2, ensure_ascii=False))
