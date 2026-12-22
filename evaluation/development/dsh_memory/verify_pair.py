"""Recompute results from minimized evidence, or verify the exported rollups alone."""

import json
import sys
from collections import Counter

from common import BASELINE, HERE, POLICY, W, identity, original
from grade import detect, rework
from measurement import observations, self_test
from meter import FIELDS, charge, reserve
from runtime import read, sha, stamp, write
from summary import summarize as original_summary
from summary import usage
from verify import case_audit

OUT = HERE / "results.json"


def summarize(rows):
    """Keep the older rework counter available under an explicit name."""
    aggregate = original_summary(rows)
    for arm in "AB":
        jobs = [r for r in rows if r["arm"] == arm]
        group = aggregate[arm]
        group["legacy_measured_rework"] = group.pop("measured_rework")
        group["legacy_observable_tasks"] = group.pop("observable_tasks")
        seen = [r["verification"] for r in jobs]
        counts = [r["corrected_rework"] for r in seen if r["corrected_rework"] is not None]
        group.update(
            corrected_rework=sum(counts) if counts else None,
            observable_tasks=len(counts),
            strict_with_verification=sum(r["strict_with_verification"] for r in jobs),
            **{
                name: sum(r[name] for r in seen)
                for name in [
                    "required",
                    "observed_at_delivery",
                    "passed_at_delivery",
                    "minimum_met",
                    "new_complete",
                    "new_test_ids",
                    "new_passed_at_delivery",
                    "minimum_replay_passed",
                    "exact_repeats",
                ]
            },
        )
    return aggregate


def carried(folder):
    raw = read(folder / "observations.json")
    total = Counter()
    for counts in raw["requests"]:
        total.update(counts)
    top = sorted(raw["displays"], key=lambda r: -r["bytes"])[:5]
    return dict(
        bytes_across_requests=dict(total), heaviest=top, tool_display_count=len(raw["displays"])
    )


def test_use(entry, checks, suites):
    """An exact named request, a broad request and an executed ID are distinct."""
    out = []
    for target in entry.get("tests", []):
        if target.get("runner") != "unittest" or not target["path"].startswith("tests/"):
            continue
        module = target["path"][6:].removesuffix(".py").replace("/", ".")
        label = module + "." + target["symbol"]
        supplied = target.get("check_label")
        assert not supplied or supplied == label
        events = []
        for check in checks:
            named = label in check["labels"]
            value = check.get("events", {}).get(label)
            if not named and not value:
                continue
            events.append(
                dict(
                    request=check["at_call"],
                    explicit=named,
                    baseline=check["labels"] == suites,
                    outcome=value,
                )
            )
        out.append(dict(label=label, dotted_hint=bool(supplied), events=events))
    return out


def use_signals(folder, memory, checks, suites):
    """In either arm, show any operations on the preselected public files."""
    obs = read(folder / "observations.json")
    changed = read(folder / "verdict.json")["sources"]
    out = []
    for idx, r in enumerate(memory["evidence"], 1):
        ref = "E" + str(idx)
        operations = [
            op for op in obs["displays"] if ref in op["refs"] and op.get("error") is False
        ]
        out.append(
            dict(
                ref=ref,
                title=r["title"],
                kind=r["kind"],
                read=[op["issued_after"] for op in operations if op["category"] == "read"],
                write=[op["issued_after"] for op in operations if op["category"] == "write"],
                source_in_patch=sorted(set(r["sources"]) & changed.keys()),
                file_events=[
                    dict(
                        request=op["issued_after"],
                        action=op["category"],
                        source=r["sources"][op["source_index"][ref] - 1],
                    )
                    for op in operations
                ],
                checks=test_use(r, checks, suites),
            )
        )
    return out


def product_trace(folder, memory, wire):
    from session import node_metadata

    path = folder / "trace.jsonl"
    if not path.exists():
        return {"trace": "unavailable"}
    report = read(folder / "report.json")
    assert node_metadata(path) == report
    assert report["head"] == memory["head"] and report["revision"] == memory["revision"]
    catalog = read(folder / "catalog.json")["items"]
    assert [(item["ref"], item["version"]) for item in catalog] == [
        (item["ref"], item["version"]) for item in report["items"]
    ]
    signals = []
    for entry, resolved in zip(report["items"], catalog, strict=True):
        signals.append(
            {
                **{k: v for k, v in entry.items() if k not in ("section", "version")},
                **{
                    k: v
                    for k, v in resolved.items()
                    if k in ("title", "section_title", "section_id", "kind")
                },
            }
        )
    return {
        "terminal": report["terminal"],
        "selected": signals,
        "trace_requests": report["context"]["requests"],
        "transport_count_agrees": len(wire) == report["context"]["requests"],
        "included": report["context"]["included"],
        "detail_reads": read(folder / "detail.json"),
        "largest_growth": report["context"]["largestGrowth"],
        "display_summary": report["displays"],
        "ranking": report["ranking"],
        "degraded": report["degraded"],
        "partial": report["partial"],
    }


def session(frozen, job, ledger):
    slot, q, arm = job["slot"], job["q"], job["arm"]
    folder = W / "runs" / slot
    case = frozen["tasks"][q]
    rows = [r for r in ledger if r["slot"] == slot]
    finish = read(folder / "finish.json")
    assert finish["seal"] == sha((folder / "session.json").read_bytes())
    files = ("session.json", "wire.json", "checks.json", "observations.json", "detail.json")
    hashes = {name: sha((folder / name).read_bytes()) for name in files}
    for name in ("recall.json", "report.json", "catalog.json", "trace.jsonl"):
        if (folder / name).exists():
            hashes[name] = sha((folder / name).read_bytes())
    assert stamp(hashes) == finish["evidence"]
    record = read(folder / "session.json")
    checks = read(folder / "checks.json")
    v = read(folder / "verdict.json")
    observed = read(folder / "observed.json")
    wire = read(folder / "wire.json")
    assert len(wire) == record["requests"] and record["assisted"] == (arm == "B")
    assert (
        record["task_sha256"] == case["task_sha256"]
        and record["head"] == v["head"] == case["origin"]["start"]
    )
    assert rows and len(rows) == finish["billed_requests"] <= POLICY["per_session"]
    assert len(wire) == len(rows) + int(finish["state"] == "step_limit")
    assert all(
        r["bytes"] == w["bytes"]
        and w["model"] == "deepseek-flash"
        and w["max_tokens"] == r["max_tokens"]
        for r, w in zip(rows, wire[: len(rows)], strict=True)
    )
    assert wire[0]["exact"] == (arm == "B")
    if arm == "A":
        assert all(not w["exact"] and not w["recalls"] for w in wire)
        assert "recall.json" not in hashes and not finish["trace_received"]
    assert finish["state"] != "infrastructure"
    submitted = (
        finish["state"] == "sealed"
        and record["status"] == 0
        and record["final"]
        and rows[-1]["stop"] == "end_turn"
    )
    assert not v["qualified"] or submitted
    assert all(v[k] == n for k, n in rework(checks, record["start"], record["end"]).items())
    after = read(folder / "visible.json")
    base = read(W / "calibration" / q / "base.json")["events"]
    required = sorted(
        k for k, val in base.items() if val == "pass" and k not in case["retired"]
    )
    assert stamp(required) == case["minimum_sha256"]
    labels = [
        k.removeprefix("tests/").removesuffix(".py").replace("/", ".") for k in v["new_tests"]
    ]
    new_ids = {
        k
        for key in ("student", "reference")
        for k in observed.get(key, {}).get("events", {})
        if any(k.startswith(p + ".") for p in labels)
    }
    if labels:
        for name in ["historical", *case["tests"]["controls"]]:
            assert v["details"][name] == detect(observed["reference"], observed[name], labels)
    audit = case_audit(observed, v)
    verification = observations(checks, required, case["retired"], record, new_ids)
    verification.update(
        minimum_replay_passed=sum(after["events"].get(k) == "pass" for k in required),
        retired_failures=len(set(case["retired"]) & after["issues"].keys()),
        common_check_invocations=sum(c["labels"] == case["suites"] for c in checks),
    )
    peer = next(r for r in frozen["order"] if r["q"] == q and r["arm"] == "B")
    reference = W / "runs" / peer["slot"] / "recall.json"
    assert sha(reference.read_bytes()) == case["memory_sha256"]
    memory = read(reference)
    out = {
        **job,
        **usage(rows),
        **{
            k: v[k]
            for k in (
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
        },
        "session_end": "submitted"
        if submitted
        else (
            finish["state"]
            if finish["state"] != "sealed"
            else ("output_limit" if rows[-1].get("stop") == "max_tokens" else "client_failure")
        ),
        "session_exit": record["status"],
        "elapsed": record["seconds"],
        "receipt": finish["seal"],
        "tool_calls": sum(record["tools"].values()),
        "failed_tools": record["tool_errors"],
        "sources": sorted(v["sources"]),
        "new_tests": sorted(v["new_tests"]),
        "unexpected": len(v["unexpected"]),
        "new_tests_passed": v.get("new_tests_passed", 0),
        "reference_issues": len(v.get("reference_issues", {})),
        "faults_detected": sorted(
            n for n, d in v["details"].items() if d and n != "historical"
        ),
        "test_audit": audit,
        "verification": verification,
        "strict_with_verification": bool(
            v["qualified"] and verification["minimum_met"] and verification["new_complete"]
        ),
        "stops": dict(Counter(r.get("stop", "unknown") for r in rows)),
        "largest_output": max(r["usage"]["output_tokens"] for r in rows),
        "exact_memory_requests": sum(r["exact"] for r in wire[: len(rows)]),
        "carriage": carried(folder),
        "memory_file_overlap": use_signals(folder, memory, checks, case["suites"]),
        "memory": product_trace(folder, memory, wire) if arm == "B" else None,
        "recall_seconds": record["recall_seconds"],
        "judge_hash": stamp(observed),
    }
    return out


def private_results():
    frozen = read(W / "freeze.json")
    assert frozen == read(HERE / "frozen.json") and frozen["files"] == identity()
    ledger = read(W / "meter.json")
    assert len(ledger) <= POLICY["calls"]
    spent = 0
    for number, r in enumerate(ledger, 1):
        assert (
            r["ordinal"] == number
            and r["completed"]
            and r["status"] == 200
            and r["tls"]
            and r["posted"]
        )
        assert r["thinking"] and r["model"] == r["provider_model"] == frozen["model"]
        assert r["max_tokens"] == POLICY["max_tokens"]
        assert "2026-12-18T17" <= r["utc"] < "2026-12-20T00"
        assert r["reserved"] == reserve(r["bytes"], r["max_tokens"])
        assert spent + r["reserved"] <= POLICY["nano_usd"]
        assert r["accounted"] == charge(r["usage"]) <= r["reserved"]
        spent += r["accounted"]
    rows = [session(frozen, j, ledger) for j in frozen["order"]]
    assert [r["slot"] for r in ledger] == [
        r["slot"] for r in rows for _ in range(r["requests"])
    ]
    return dict(
        freeze_sha256=sha((W / "freeze.json").read_bytes()),
        meter_sha256=sha((W / "meter.json").read_bytes()),
        sessions=rows,
        summary=summarize(rows),
        all_calls=usage(ledger),
    )


def recorded(data):
    self_test()
    prior = original()
    f = read(HERE / "frozen.json")
    assert f["product"] == BASELINE and f["policy"] == POLICY and f["order"] == prior["order"]
    assert f["files"] == identity() and data["freeze_sha256"] == sha(
        (HERE / "frozen.json").read_bytes()
    )
    assert data["summary"] == summarize(data["sessions"])
    for job, r in zip(f["order"], data["sessions"], strict=True):
        assert all(r[k] == v for k, v in job.items())
        q = r["q"]
        for k in ("origin", "input", "tests"):
            assert f["tasks"][q][k] == prior["tasks"][q][k]
        assert r["tokens"] == sum(r[k] for k in FIELDS)
        assert r["requests"] == sum(r["stops"].values()) <= POLICY["per_session"]
        assert r["largest_output"] <= POLICY["max_tokens"]
        assert r["detected"] == len(r["faults_detected"]) <= r["available"]
        checks = r["verification"]
        assert checks["required"] == f["tasks"][q]["minimum_count"]
        assert (
            0
            <= checks["passed_at_delivery"]
            <= checks["observed_at_delivery"]
            <= checks["ever_observed"]
            <= checks["required"]
        )
        assert checks["minimum_met"] == (checks["passed_at_delivery"] == checks["required"])
        assert (
            0
            <= checks["new_passed_at_delivery"]
            <= checks["new_observed"]
            <= checks["new_test_ids"]
        )
        assert checks["new_complete"] == (
            0 < checks["new_test_ids"] == checks["new_passed_at_delivery"]
        )
        assert r["strict_with_verification"] == (
            r["qualified"] and checks["minimum_met"] and checks["new_complete"]
        )
        assert checks["corrected_rework"] is None or checks["corrected_rework"] == len(
            checks["corrected_failure_calls"]
        )
        assert r["peak_nano_usd"] == charge(r)
        assert r["estimated_nano_usd"] * 2 == r["peak_nano_usd"]
        assert r["qualified"] == bool(
            r["behavior"]
            and not r["unexpected"]
            and r["new_tests_green"]
            and r["reference_green"]
            and (r["historical"] or r["detected"])
            and r["session_end"] == "submitted"
        )
        assert bool(r["exact_memory_requests"]) == (r["arm"] == "B")
    for k in (*FIELDS, "requests", "tokens", "peak_nano_usd", "estimated_nano_usd"):
        assert data["all_calls"][k] == sum(r[k] for r in data["sessions"])
    assert data["all_calls"]["peak_nano_usd"] <= POLICY["nano_usd"]
    assert data["all_calls"]["requests"] <= POLICY["calls"]
    print(json.dumps(data["summary"], indent=2))


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Assertions required")
    if sys.argv[1:] == ["--collect"]:
        data = private_results()
        recorded(data)
        write(W / "results.json", data)
    elif sys.argv[1:] in (["--recorded"], ["--evidence"]):
        data = read(OUT)
        recorded(data)
        if sys.argv[1:] == ["--evidence"]:
            assert private_results() == data == read(W / "results.json")
            print("All four private sessions, usage, traces and verdicts match.")
    else:
        sys.exit("--recorded, --evidence or --collect")
