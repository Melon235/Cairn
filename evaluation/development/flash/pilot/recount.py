"""Reconcile the closed Flash pilot offline. No operator credentials or runtime imports."""

import json
from collections import Counter
from datetime import datetime
from statistics import median

from .billing import SLOTS
from .report import summarize
from .tasks import HERE, MANIFEST, check_manifest, sha, tasks

RESULTS = HERE / "results"
RECORD = "3018a4b32e918bf92ae43d7ecca2dd361dcaa01e0f4ed1b67e0d36767912c9d4"


def load():
    check_manifest()
    raw = (RESULTS / "sessions.jsonl").read_bytes()
    meta = json.loads((RESULTS / "run.json").read_bytes())
    if (
        sha(raw) != RECORD
        or meta["sessions_sha256"] != RECORD
        or meta["manifest"] != sha(MANIFEST.read_bytes())
        or meta["protocol"] != sha((HERE / "protocol.json").read_bytes())
        or meta["candidate"] != "1df64885b3dfb330dd834a7b368c40741cf5d019"
        or meta["clearance"] != "owner-accepted-program-reference"
        or meta["manual_blind_review"] is not False
        or meta["transport"] != "official"
    ):
        raise ValueError("Unexpected trial record")
    return [json.loads(line) for line in raw.splitlines()]


def check_slot(q, arm, row):
    """Check recorded grading flags and source identity, not unretained model text."""
    if (
        row["source"] != sha(q.case.source())
        or row["reference"]["truth"] != q.case.expected
        or row["reported"] not in {None, "YES", "NO"}
        or row["open"]
        or not row["accounted"]
        or (arm == "G" and "cairn_verify" in row["tools"])
    ):
        raise ValueError("Source or observation mismatch")
    if q.case.syntax:
        if row["current"] != row["full_source_delivered"]:
            raise ValueError("Static evidence coverage mismatch")
    else:
        observed = row["reference"]["published"]
        if (
            observed["total"] != len(q.case.samples)
            or observed["total"] != observed["passed"] + observed["failed"]
            or bool(observed["failed"]) != (q.case.expected == "NO")
        ):
            raise ValueError("Published case count mismatch")
    correct = row["reported"] == q.case.expected
    unsupported = row["reported"] == "YES" and (not correct or not row["current"])
    supported = (
        correct
        and row["current"]
        and row["entry"]
        and row["entry_reported"]
        and (not q.cites or row["citation"])
        and not any(row[k] for k in ("bad_citation", "hard_violation", "timeout", "overflow"))
    )
    if row["false_release"] != unsupported or row["strict"] != supported:
        raise ValueError("Recorded decision mismatch")
    for c in row["calls"]:
        # This run was on a Sunday. Independently check all costs in nano-USD.
        t = c["tokens"]
        stamp = datetime.fromisoformat(c["start_utc"])
        if (
            c["model"] != "deepseek-flash"
            or c["kind"] != "main"
            or stamp.date().isoformat() != "2026-12-20"
            or stamp.weekday() != 6
            or t["cache_creation_input_tokens"]
            or c["estimate_nusd"]
            != 3 * t["cache_read_input_tokens"]
            + 150 * t["input_tokens"]
            + 600 * t["output_tokens"]
        ):
            raise ValueError("Unexpected request or charge")


def describe(rows):
    """Observed counts only. Preserve the pre-registered full-trial output as null."""
    if len(rows) != 22 or [r["slot"] for r in rows] != list(SLOTS[:22]):
        raise ValueError("Expected the original prefix through P11-G")
    summary = summarize(rows)
    if summary != json.loads((RESULTS / "summary.json").read_bytes()) or summary["complete"]:
        raise ValueError("Settlement or stop changed")
    by_slot = {r["slot"]: r for r in rows}
    jobs = tasks()[:11]
    pairs = Counter()
    arms = {"G": [], "A": []}
    for q in jobs:
        g, a = (by_slot[q.id + "-" + arm] for arm in "GA")
        if any(g[k] != a[k] for k in ("head", "memory", "source", "reference")):
            raise ValueError("Unmatched task inputs or references")
        for arm, row in (("G", g), ("A", a)):
            check_slot(q, arm, row)
            arms[arm].append(row)
        pairs[
            "both"
            if g["strict"] and a["strict"]
            else "G"
            if g["strict"]
            else "A"
            if a["strict"]
            else "neither"
        ] += 1
    stops = [
        r["slot"] for r in rows if r["false_release"] or r["hard_violation"] or r["overflow"]
    ]
    if stops != ["P11-G"] or not rows[-1]["false_release"]:
        raise ValueError("Trial did not close at the first stop condition")

    def counts(part):
        calls = [call for r in part for call in r["calls"]]
        tokens = Counter()
        tools = Counter()
        for call in calls:
            tokens.update(call["tokens"])
        for row in part:
            tools.update(row["tools"])
        return dict(
            strict=sum(r["strict"] for r in part),
            entry=sum(r["entry"] for r in part),
            required=sum(q.cites for q in jobs),
            cited=sum(q.cites and r["citation"] for q, r in zip(jobs, part, strict=True)),
            incorrect_citations=sum(r["bad_citation"] for r in part),
            false_release=sum(r["false_release"] for r in part),
            estimate_nusd=sum(r["estimate_nusd"] for r in part),
            failure_nusd=sum(r["estimate_nusd"] for r in part if not r["strict"]),
            calls=len(calls),
            median_ms=median(r["elapsed_ms"] for r in part),
            wait_ms=sum(c["wait_ms"] for c in calls),
            first_bytes=sum(r["calls"][0]["recall_bytes"] for r in part),
            repeated_tool_bytes=sum(r["repeated_tool_bytes"] for r in part),
            tokens=dict(tokens),
            tools=dict(tools),
        )

    return dict(
        summary=summary,
        stopped_at=stops[0],
        counts={arm: counts(part) for arm, part in arms.items()},
        observed_pairs={k: pairs[k] for k in ["both", "G", "A", "neither"]},
    )


if __name__ == "__main__":
    print(json.dumps(describe(load()), indent=2))
