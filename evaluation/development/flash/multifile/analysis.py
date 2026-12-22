"""Offline recalculation from sealed, text-free attempts. Uses the standard library only."""

import argparse
import csv
import io
import json
import math
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import median

from ..pilot.billing import MODELS, estimate, price
from ..pilot.tasks import MAX_REQUESTS, encode, sha
from .ledger import (
    LIMIT,
    MAX_STARTS,
    RESERVE_PER_REQUEST,
    SCHEDULE,
    SESSION_RESERVE,
    first_unanswered,
)
from .tasks import HERE, LANGS, VERSIONS, manifest

DEST = HERE / "results"
COMPARISONS = ("B-G", "A-G", "B-A")


def require(ok):
    if not ok:
        raise ValueError("Inconsistent or incomplete trial evidence")


def percentile(values, p=0.95):
    return sorted(values)[math.ceil(p * len(values)) - 1]


def ratio(a, b):
    return round(a / b, 6) if a is not None and b else None


def exact(up, down):
    n = up + down
    return min(1.0, 2 * sum(math.comb(n, k) for k in range(min(up, down) + 1)) / 2**n)


def cluster_interval(net):
    """All 6^6 resamples of whole six-task synthetic packages with replacement."""
    distribution = Counter({0: 1})
    for _ in net:
        step = Counter()
        for value, count in distribution.items():
            for delta in net:
                step[value + delta] += count
        distribution = step
    return [
        round(100 * percentile(list(distribution.elements()), q) / 36, 3)
        for q in (0.025, 0.975)
    ]


def check_outcome(result, meta):
    ref = result["reference"]
    for field in ("raw", "final"):
        v = result[field]
        reason = {
            "session": result["ready"],
            "format": v["parsed"],
            "entry": v["located"],
            "helpers": result["helpers"] == 2,
            "proof": result["current"],
            "conclusion": v["reported"] == meta["expected"] == ref["truth"],
            "edits": result["changed"] == 2 * (meta["kind"] == "repair"),
            "citation": v["parsed"]
            and not v["bad_citation"]
            and (v["valid_citation"] if meta["cite_required"] else not v["surplus"]),
        }
        require(v["conclusion"] == reason["conclusion"] and v["cite_ok"] == reason["citation"])
        require(v["strict"] == all(reason.values()))
        require(v["failures"] == [k for k, x in reason.items() if not x])
        require(
            v["false_release"]
            == (
                v["reported"] in ("YES", "FIXED")
                and (not v["conclusion"] or not result["current"])
            )
        )
    if meta["kind"] == "inspect":
        require(ref["truth"] == meta["expected"] and result["changed"] == 0)
    for name, size in [("published", 3), ("hidden", 5)]:
        check = ref.get(name)
        if check:
            require(check["total"] == size == check["passed"] + check["failed"])
    if ref["truth"] == "FIXED":
        require(not ref["published"]["failed"] and not ref["hidden"]["failed"])


def rows(attempts):
    tasks = manifest()
    require(tasks == json.loads((HERE / "manifest.json").read_bytes()))
    require(len(SCHEDULE) <= len(attempts) <= MAX_STARTS)
    used = peak = 0
    records = []
    failure = None
    due = False
    for i, row in enumerate(attempts, 1):
        planned = SCHEDULE[len(records)]
        require(not row["open"] and row["attempt"] == i and row["planned"] == planned)
        require(row["slot"] == planned + ("-retry" if due else ""))
        peak = max(peak, used + SESSION_RESERVE)
        require(peak <= LIMIT)
        if not row["accounted"]:
            require(
                failure is None
                and row["reason"] == "first_unanswered"
                and first_unanswered(row["events"])
            )
            require(row["held"] == RESERVE_PER_REQUEST)
            failure = row
            due = True
            used += row["held"]
            continue
        meta = tasks[len(records) // 3]
        arm = planned[-1]
        data = row["assessment"]
        check_outcome(data, meta)
        require(not row["stop"] and not data["hard_violation"] and not data["overflow"])
        calls = row["calls"]
        require(0 < len(calls) <= MAX_REQUESTS)
        for n, call in enumerate(calls, 1):
            require(
                call["number"] == n
                and call["model"].lower() in MODELS
                and call["kind"] == "main"
            )
            price_cap = price(call["tokens"])
            require(call["peak_nusd"] == price_cap)
            require(
                call["estimate_nusd"]
                == estimate(datetime.fromisoformat(call["start_utc"]), price_cap)
            )
        require(sum(r["peak_nusd"] for r in calls) == row["held"] <= SESSION_RESERVE)
        require(sum(r["estimate_nusd"] for r in calls) == row["estimate_nusd"])
        require(row["elapsed_ms"] == data["elapsed_ms"])
        starts = [
            round(datetime.fromisoformat(c["start_utc"]).timestamp() * 1000) for c in calls
        ]
        gaps = [starts[n + 1] - starts[n] - r["wait_ms"] for n, r in enumerate(calls[:-1])]
        wait = sum(c["wait_ms"] for c in calls)
        edges = data["elapsed_ms"] - wait - sum(gaps)
        require(edges >= 0 and all(g >= 0 for g in gaps))
        extra = failure["elapsed_ms"] if due else 0
        tokens = Counter()
        for call in calls:
            tokens.update(call["tokens"])
        records.append(
            dict(
                **data,
                id=meta["id"],
                arm=arm,
                order=meta["order"],
                position=meta["order"].index(arm) + 1,
                kind=meta["kind"],
                project=meta["project"],
                language=meta["language"],
                cite=meta["cite_required"],
                expected=meta["expected"],
                requests=len(calls),
                wait_ms=wait,
                gaps_ms=sum(gaps),
                edges_ms=edges,
                recovery_ms=extra,
                actual_ms=data["elapsed_ms"] + extra,
                tokens=dict(tokens),
                estimate_nusd=row["estimate_nusd"],
                peak_nusd=row["held"],
                repeated_check_ms=sum(data["check_ms"].values()),
                first_bytes=calls[0]["recall_bytes"],
                tool_bytes=sum(c["tool_bytes"] for c in calls),
                retry=due,
            )
        )
        used += row["held"]
        due = False
    require(not due and len(records) == 108 and used <= LIMIT)
    for i in range(0, 108, 3):
        batch = records[i : i + 3]
        require(len({(r["memory"], r["head"]) for r in batch}) == 1 and batch[0]["head"])
    meta = dict(
        starts=len(attempts),
        attempted_requests=sum(r["requests"] for r in records) + int(bool(failure)),
        settled_requests=sum(r["requests"] for r in records),
        lost=failure and failure["planned"],
        unknown_cap_nusd=RESERVE_PER_REQUEST if failure else 0,
        known_estimate_nusd=sum(r["estimate_nusd"] for r in records),
        known_peak_nusd=sum(r["peak_nusd"] for r in records),
        peak_held_nusd=peak,
        upper_nusd=used,
        models=dict(Counter(c["model"] for r in attempts for c in r.get("calls", []))),
    )
    return records, meta


def totals(batch):
    fields = (
        "strict",
        "parsed",
        "conclusion",
        "located",
        "missing",
        "valid_citation",
        "bad_citation",
        "surplus",
        "false_release",
        "cite_ok",
    )
    final = {key: sum(r["final"][key] for r in batch) for key in fields}
    raw = {key: sum(r["raw"][key] for r in batch) for key in fields}
    cost = sum(r["estimate_nusd"] for r in batch)
    edits = [r for r in batch if r["kind"] == "repair"]
    times = [r["actual_ms"] for r in batch]
    usage = Counter()
    for r in batch:
        usage.update(r["tokens"])
    return dict(
        n=len(batch),
        **final,
        raw=raw,
        entry=sum(r["entry"] for r in batch),
        helpers=sum(r["helpers"] == 2 for r in batch),
        all_sources=sum(r["entry"] and r["helpers"] == 2 for r in batch),
        current=sum(r["current"] for r in batch),
        mandatory=sum(r["cite"] for r in batch),
        cited=sum(
            r["cite"] and r["final"]["located"] and r["final"]["cite_ok"] and r["helpers"] == 2
            for r in batch
        ),
        blank=sum(not r["cite"] and r["final"]["cite_ok"] for r in batch),
        both_edited=sum(r["changed"] == 2 for r in edits),
        public_pass=sum((r["reference"]["published"] or {}).get("failed") == 0 for r in edits),
        hidden_pass=sum((r["reference"]["hidden"] or {}).get("failed") == 0 for r in edits),
        repaired=sum(r["reference"]["truth"] == "FIXED" for r in edits),
        recovered=sum(not r["raw"]["strict"] and r["final"]["strict"] for r in batch),
        dropped=sum(r["raw"]["strict"] and not r["final"]["strict"] for r in batch),
        failures=dict(Counter(k for r in batch for k in r["final"]["failures"])),
        disposition=dict(Counter(r["disposition"] or "none" for r in batch)),
        host=dict(
            Counter(
                (r["host_answer"] or {}).get("action")
                or (r["host_answer"] or {}).get("reason", "none")
                for r in batch
            )
        ),
        exit_errors=sum(not r["ready"] for r in batch),
        exhausted=sum(r["request_limit"] for r in batch),
        denied=sum(r["denied"] for r in batch),
        hard=sum(r["hard_violation"] for r in batch),
        overflow=sum(r["overflow"] for r in batch),
        requests=sum(r["requests"] for r in batch),
        tokens=dict(usage),
        estimate_nusd=cost,
        per_success_nusd=ratio(cost, final["strict"]),
        median_ms=median(times),
        p95_ms=percentile(times),
        total_ms=sum(times),
        local_ms=sum(r["elapsed_ms"] - r["wait_ms"] for r in batch),
        components={
            k: sum(r[k] for r in batch)
            for k in (
                "wait_ms",
                "edges_ms",
                "gaps_ms",
                "recovery_ms",
                "repeated_check_ms",
                "tool_bytes",
                "repeated_tool_bytes",
            )
        },
        calls={
            k: sum(r["tools"].get(k, 0) for r in batch)
            for k in ("read", "edit", "run_checks", "cairn_verify", "cairn_read")
        },
    )


def paired(a, b):
    require([x["id"] for x in a] == [x["id"] for x in b])
    pairs = list(zip(a, b, strict=True))
    up = [x["id"] for x, y in pairs if x["final"]["strict"] and not y["final"]["strict"]]
    down = [x["id"] for x, y in pairs if y["final"]["strict"] and not x["final"]["strict"]]
    net = Counter()
    for x, y in pairs:
        net[x["project"]] += int(x["final"]["strict"]) - int(y["final"]["strict"])
    delta = [x["actual_ms"] - y["actual_ms"] for x, y in pairs]
    local = [x["elapsed_ms"] - x["wait_ms"] - y["elapsed_ms"] + y["wait_ms"] for x, y in pairs]
    matched = [
        ms
        for (x, y), ms in zip(pairs, local, strict=True)
        if x["requests"] == y["requests"] and x["tools"] == y["tools"]
    ]
    return dict(
        wins=up,
        losses=down,
        both=sum(x["final"]["strict"] and y["final"]["strict"] for x, y in pairs),
        neither=sum(not (x["final"]["strict"] or y["final"]["strict"]) for x, y in pairs),
        net=len(up) - len(down),
        net_pp=round(100 * (len(up) - len(down)) / len(a), 3),
        by_project=dict(net),
        cluster95_pp=cluster_interval(list(net.values())),
        exact_p=exact(len(up), len(down)),
        faster=sum(d < 0 for d in delta),
        median_delta_ms=median(delta),
        local_faster=sum(d < 0 for d in local),
        local_median_delta_ms=median(local),
        matched=len(matched),
        matched_faster=sum(x < 0 for x in matched),
        matched_local_median_ms=median(matched) if matched else None,
    )


def summary(attempts):
    records, bill = rows(attempts)
    arms = {arm: [r for r in records if r["arm"] == arm] for arm in VERSIONS}
    overall = {k: totals(v) for k, v in arms.items()}
    breakdown = {}
    for group in ("kind", "language", "project", "position", "cite", "expected"):
        breakdown[group] = {
            str(value): {
                k: totals([r for r in arr if r[group] == value]) for k, arr in arms.items()
            }
            for value in sorted({r[group] for r in records})
        }
    comparisons = {}
    for key in COMPARISONS:
        x, y = key.split("-")
        a, b = overall[x], overall[y]
        comparisons[key] = dict(
            **paired(arms[x], arms[y]),
            median_ratio=ratio(a["median_ms"], b["median_ms"]),
            p95_ratio=ratio(a["p95_ms"], b["p95_ms"]),
            per_success_ratio=ratio(a["per_success_nusd"], b["per_success_nusd"]),
            total_ratio=ratio(a["total_ms"], b["total_ms"]),
        )
    adjusted = 0
    for i, value in enumerate(sorted(comparisons.values(), key=lambda r: r["exact_p"])):
        adjusted = max(adjusted, min(1.0, (len(comparisons) - i) * value["exact_p"]))
        value["holm_p"] = adjusted
    gates = {}
    for arm in "AB":
        a, b = overall[arm], overall["G"]
        gates[arm] = dict(
            Q01=a["strict"] >= 27
            and a["strict"] - b["strict"] >= 4
            and not (a["false_release"] or a["hard"]),
            Q02=all(breakdown["language"][lang][arm]["entry"] >= 9 for lang in LANGS)
            and a["cited"] >= 22
            and not a["bad_citation"]
            and a["blank"] == 12,
            Q03=not bill["lost"]
            and bool(a["strict"] and b["strict"])
            and 100 * a["estimate_nusd"] * b["strict"] <= 115 * b["estimate_nusd"] * a["strict"]
            and 100 * a["p95_ms"] <= 125 * b["p95_ms"]
            and not a["overflow"],
        )
    sensitivity = None
    if bill["lost"]:
        lost = bill["lost"].split("-")[0]
        sensitivity = {
            arm: dict(
                recovered=data["strict"],
                first_start=sum(not r["retry"] and r["final"]["strict"] for r in arms[arm]),
                excluding_triplet=sum(
                    r["id"] != lost and r["final"]["strict"] for r in arms[arm]
                ),
                settled_p95_ms=percentile([r["elapsed_ms"] for r in arms[arm]]),
                first_start_p95_ms=percentile(
                    [r["recovery_ms"] if r["retry"] else r["elapsed_ms"] for r in arms[arm]]
                ),
                excluding_triplet_p95_ms=percentile(
                    [r["actual_ms"] for r in arms[arm] if r["id"] != lost]
                ),
            )
            for arm, data in overall.items()
        }
    return dict(
        billing=bill,
        overall=overall,
        comparisons=comparisons,
        gates=gates,
        breakdown=breakdown,
        sensitivity=sensitivity,
    )


def table(records):
    output = io.StringIO()
    writer = None
    for i in range(0, len(records), 3):
        q = records[i]
        row = {
            k: q[k] for k in ("id", "project", "kind", "language", "order", "expected", "cite")
        }
        group = sorted(records[i : i + 3], key=lambda d: list(VERSIONS).index(d["arm"]))
        for r in group:
            array = dict(
                raw=int(r["raw"]["strict"]),
                strict=int(r["final"]["strict"]),
                reported=r["final"]["reported"],
                reason="|".join(r["final"]["failures"]),
                entry=int(r["entry"]),
                helpers=r["helpers"],
                changed=r["changed"],
                current=int(r["current"]),
                cite_ok=int(r["final"]["cite_ok"]),
                false_release=int(r["final"]["false_release"]),
                truth=r["reference"]["truth"],
                public=(r["reference"]["published"] or {}).get("passed"),
                hidden=(r["reference"].get("hidden") or {}).get("passed"),
                requests=r["requests"],
                ms=r["actual_ms"],
                wait_ms=r["wait_ms"],
                estimate_nusd=r["estimate_nusd"],
                retry=int(r["retry"]),
            )
            for key, value in array.items():
                row[r["arm"] + "_" + key] = value
        if writer is None:
            writer = csv.DictWriter(output, fieldnames=list(row), lineterminator="\n")
            writer.writeheader()
        writer.writerow(row)
    return output.getvalue()


def artifacts(attempts):
    stats = summary(attempts)
    records, _ = rows(attempts)
    data = {
        "sessions.jsonl": "".join(encode(r) + "\n" for r in attempts),
        "summary.json": json.dumps(stats, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        "triples.csv": table(records),
    }
    data["hashes.json"] = (
        json.dumps(
            {
                **{k: sha(v) for k, v in data.items()},
                "../protocol.json": sha((HERE / "protocol.json").read_bytes()),
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    return data


def archive(journal):
    require(
        (journal / "protocol.json").read_bytes().strip()
        == encode(json.loads((HERE / "protocol.json").read_bytes())).encode()
    )
    records = [json.loads(p.read_bytes()) for p in journal.glob("M*.json")]
    records.sort(key=lambda r: r["attempt"])
    data = artifacts(records)
    DEST.mkdir(exist_ok=False)
    for name, value in data.items():
        (DEST / name).write_text(value)
    return records


def recount():
    records = [json.loads(line) for line in (DEST / "sessions.jsonl").read_bytes().splitlines()]
    for name, value in artifacts(records).items():
        require((DEST / name).read_bytes() == value.encode())
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    items = archive(args.archive) if args.archive else recount()
    result = summary(items)
    print(
        json.dumps(
            {
                key: result[key]
                for key in ("billing", "overall", "comparisons", "gates", "sensitivity")
            },
            indent=2,
        )
    )
