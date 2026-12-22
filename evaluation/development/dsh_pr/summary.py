"""Summarize sealed measurements. No API or model dependency."""

import datetime
import json
import os
import sys
from pathlib import Path

if __name__ == "__main__" and sys.argv[1:] == ["--recorded"]:
    # The recorded check only needs the exported files.
    os.environ.setdefault("W", str(Path(__file__).resolve().parent))
    os.environ.setdefault("R", str(Path(__file__).resolve().parent))


from freeze import identify  # noqa: E402
from meter import FIELDS, charge  # noqa: E402
from runtime import G, W, read, sha, stamp, write  # noqa: E402


def usage(rows):
    counts = {key: sum(r["usage"].get(key, 0) for r in rows) for key in FIELDS}
    peak = sum(charge(r["usage"]) for r in rows)

    def price(row):
        utc = datetime.datetime.fromisoformat(row["utc"])
        high = utc.weekday() < 5 and utc.hour in (1, 2, 3, 6, 7, 8, 9)
        return charge(row["usage"]) // (1 if high else 2)

    return dict(
        **counts,
        tokens=sum(counts.values()),
        requests=len(rows),
        peak_nano_usd=peak,
        estimated_nano_usd=sum(map(price, rows)),
    )


def seal(job, frozen, rows):
    slot = job["slot"]
    root = W / "runs" / slot
    finish = read(root / "finish.json")
    assert finish["state"] != "infrastructure"
    assert sha((root / "session.json").read_bytes()) == finish["seal"]
    sess = read(root / "session.json")
    verdict = read(root / "verdict.json")
    wire = read(root / "wire.json")
    case = frozen["tasks"][job["q"]]
    has = job["arm"] == "B"
    assert sess["head"] == case["origin"]["start"] == verdict["head"]
    assert case["task_sha256"] == sess["task_sha256"]
    assert all(
        x["model"] == frozen["model"] and x["exact"] == has and x["recalls"] == int(has)
        for x in wire
    )
    assert len(rows) == finish["billed_requests"] <= frozen["policy"]["per_session"]
    assert len(wire) == len(rows) + int(finish["state"] == "step_limit")
    assert all(a["bytes"] == b["bytes"] for a, b in zip(wire[: len(rows)], rows, strict=True))
    recall = {}
    if has:
        memory = read(root / "recall.json")
        assert (
            memory["revision"] == case["history"]["memory_revision"]
            and memory["head"] == sess["head"]
        )
        recall = dict(
            files=[m["title"] for m in memory["evidence"]],
            version=memory["revision"],
            sha256=sha((root / "recall.json").read_bytes()),
            seconds=sess["recall_seconds"],
        )
    state = finish["state"]
    if state == "sealed":
        if sess["status"] == 0 and sess["final"]:
            state = "submitted"
        else:
            state = "output_limit" if rows[-1].get("stop") == "max_tokens" else "client_failure"
    assert not verdict["qualified"] or state == "submitted"
    facts = {
        key: verdict[key]
        for key in (
            "qualified",
            "behavior",
            "upstream_required",
            "upstream_passed",
            "available",
            "detected",
            "assertion_only",
            "historical",
            "new_tests_green",
            "reference_green",
            "rework",
            "runs",
            "failures",
            "pre_fix_failures",
            "unstable",
            "revisions",
        )
    }
    counts = {
        key: len(verdict.get(key, {}))
        for key in (
            "sources",
            "new_tests",
            "unexpected",
            "upstream_issues",
            "new_test_issues",
            "reference_issues",
        )
    }
    return dict(
        **job,
        **usage(rows),
        **facts,
        **counts,
        new_tests_passed=verdict.get("new_tests_passed", 0),
        unexpected_paths=verdict["unexpected"],
        session_end=state,
        elapsed=sess["seconds"],
        session_exit=sess["status"],
        tool_calls=sum(sess["tools"].values()),
        failed_tools=sess["tool_errors"],
        recall=recall,
        snapshot=sess["tree"],
        receipt=finish["seal"],
        outcomes=stamp(read(root / "observed.json")),
    )


def summarize(data):
    result = {}
    for arm in ("A", "B"):
        rows = [r for r in data if r["arm"] == arm]
        result[arm] = {
            k: sum(r[k] for r in rows)
            for k in (
                *FIELDS,
                "tokens",
                "requests",
                "qualified",
                "behavior",
                "available",
                "detected",
                "assertion_only",
                "historical",
                "runs",
                "tool_calls",
                "failures",
                "peak_nano_usd",
                "estimated_nano_usd",
            )
        }
        result[arm].update(
            tasks=len(rows),
            submitted=sum(x["session_end"] == "submitted" for x in rows),
            measured_rework=sum(x["rework"] or 0 for x in rows),
            observable_tasks=sum(x["rework"] is not None for x in rows),
            seconds=round(sum(x["elapsed"] for x in rows), 3),
        )
    pairs = {r["q"]: {x["arm"]: x for x in data if x["q"] == r["q"]} for r in data}
    assert all(set(p) == {"A", "B"} for p in pairs.values())

    def comparison(paired):
        tokens = {k: sum(p[k]["tokens"] for p in paired) for k in "AB"}
        return dict(
            tasks=len(paired),
            tokens=tokens,
            reduction=(1 - tokens["B"] / tokens["A"]) if paired else None,
        )

    result["pairs"] = dict(
        all=comparison(list(pairs.values())),
        submitted=comparison(
            [
                p
                for p in pairs.values()
                if all(x["session_end"] == "submitted" for x in p.values())
            ]
        ),
        qualified=comparison(
            [p for p in pairs.values() if all(x["qualified"] for x in p.values())]
        ),
    )
    return result


def report():
    f = read(W / "freeze.json")
    assert f["files"] == identify()
    ledger = read(W / "meter.json")
    policy = f["policy"]
    assert len(ledger) <= policy["calls"]
    prior = 0
    for n, e in enumerate(ledger, 1):
        assert e["ordinal"] == n and e["completed"] and e.get("status") == 200
        assert e["model"] == e["provider_model"] == f["model"] and e["thinking"]
        assert prior + e["reserved"] <= policy["nano_usd"]
        assert e["accounted"] == charge(e["usage"]) <= e["reserved"]
        prior += e["accounted"]
    smoke = [x for x in ledger if x["slot"].startswith("smoke")]
    jobs = f["order"]
    rows = [seal(j, f, [x for x in ledger if x["slot"] == j["slot"]]) for j in jobs]
    assert sum(x["requests"] for x in rows) + len(smoke) == len(ledger)
    assert len({x["q"] for x in rows}) * 2 == len(rows)
    return dict(
        freeze_sha256=sha((W / "freeze.json").read_bytes()),
        meter_sha256=sha((W / "meter.json").read_bytes()),
        all_calls=usage(ledger),
        synthetic=usage(smoke),
        sessions=rows,
        summary=summarize(rows),
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O.")
    if sys.argv[1:] == ["--recorded"]:
        data = read(G / "results.json")
        assert data["summary"] == summarize(data["sessions"])
        assert data["freeze_sha256"] == sha((G / "frozen.json").read_bytes())
        assert read(G / "frozen.json")["files"] == identify()
        for k in (*FIELDS, "tokens", "requests", "peak_nano_usd", "estimated_nano_usd"):
            assert data["all_calls"][k] == data["synthetic"][k] + sum(
                v[k] for v in data["sessions"]
            )
        print("Recorded hashes and aggregates agree. No backend, judge or model rerun.")
    elif not sys.argv[1:]:
        data = report()
        write(W / "results.json", data)
        print(json.dumps(data["summary"], indent=2))
    else:
        raise SystemExit("Expected --recorded or no option")
