"""Check the expanded pair results without starting a model or reading credentials."""

import os
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
for key in ("W", "O", "R"):
    os.environ.setdefault(key, str(HERE))

from freeze import identify  # noqa: E402
from grade import relevant  # noqa: E402
from meter import FIELDS, reserve  # noqa: E402
from retest import POLICY, QUESTIONS, adaptations  # noqa: E402
from runtime import ROOT, G, W, read, sha  # noqa: E402
from summary import report, summarize  # noqa: E402

DIGEST = "e152bbec49c81c7151f27b7bf281b2b49062754450c1eaf2c0207480d0d30ccf"


def contract():
    path = HERE / "frozen.json"
    assert sha(path.read_bytes()) == DIGEST
    f = read(path)
    old = read(G / "frozen.json")
    linked = f["retest"]
    for k, name in (("baseline_protocol", "frozen.json"), ("baseline_results", "results.json")):
        assert sha((G / name).read_bytes()) == linked[k]
    assert f == {
        **old,
        "tasks": {q: old["tasks"][q] for q in QUESTIONS},
        "order": old["order"][:4],
        "policy": POLICY,
        "retest": linked,
    }
    assert [(j["q"], j["arm"]) for j in f["order"]] == [
        ("22025", "A"),
        ("22025", "B"),
        ("22040", "B"),
        ("22040", "A"),
    ]
    assert identify() == f["files"]
    assert all(sha((ROOT / k).read_bytes()) == v for k, v in linked["files"].items())
    assert {k: sha(v) for k, v in adaptations().items()} == linked["derived"]
    return f


def case_audit(observed, verdict):
    """Post-hoc readout only. Never feed individual results back into frozen scoring."""
    labels = tuple(
        p.removeprefix("tests/").removesuffix(".py").replace("/", ".") + "."
        for p in verdict["new_tests"]
    )

    def passed(key):
        return {
            name
            for name, event in observed.get(key, {}).get("events", {}).items()
            if event == "pass" and name.startswith(labels)
        }

    student = passed("student")
    reference = passed("reference")
    common = student & reference
    hits = {}
    for name, variant in observed.items():
        if name in {"upstream", "student", "reference"} or variant["exit"] != 1:
            continue
        failures = [
            event for k, event in variant["issues"].items() if k in common and relevant(event)
        ]
        if failures:
            hits[name] = dict(
                failures=len(failures), assertions=sum(e.startswith("fail:") for e in failures)
            )
    return dict(
        student_passed=len(student),
        reference_passed=len(reference),
        passed_both=len(common),
        differences=hits,
    )


def measurement():
    """Run against the raw private root or its minimized evidence copy."""
    f = contract()
    assert sha((W / "freeze.json").read_bytes()) == DIGEST
    data = report()
    data["posthoc_case_audit"] = {}
    ledger = read(W / "meter.json")
    assert data["synthetic"]["requests"] == 0
    assert all(
        r["tls"]
        and r["posted"]
        and r["max_tokens"] == POLICY["max_tokens"]
        and r["reserved"] == reserve(r["bytes"], r["max_tokens"])
        and "2026-12-18T17" <= r["utc"] < "2026-12-20T00"
        for r in ledger
    )
    for s in data["sessions"]:
        slot = s["slot"]
        root = W / "runs" / slot
        rows = [r for r in ledger if r["slot"] == slot]
        assert all(r["max_tokens"] == POLICY["max_tokens"] for r in read(root / "wire.json"))
        v = read(root / "verdict.json")
        assert v["slot"] == slot
        data["posthoc_case_audit"][slot] = case_audit(read(root / "observed.json"), v)
        s["faults_detected"] = sorted(
            k for k, d in v["details"].items() if d and k != "historical"
        )
        s["max_tokens"] = POLICY["max_tokens"]
        s["largest_output"] = max(r["usage"]["output_tokens"] for r in rows)
        s["over_old_output"] = sum(r["usage"]["output_tokens"] > 8192 for r in rows)
        s["stops"] = dict(Counter(r.get("stop", "unknown") for r in rows))
        s["last_stop"] = rows[-1].get("stop")
        if s["arm"] == "B":
            assert s["recall"]["sha256"] == f["retest"]["recalls"][slot]
    return data


def recorded():
    f = contract()
    data = read(HERE / "results.json")
    assert data["freeze_sha256"] == DIGEST
    rows = data["sessions"]
    assert len(rows) == 4 and summarize(rows) == data["summary"]
    for job, s in zip(f["order"], rows, strict=True):
        assert all(s[k] == v for k, v in job.items())
        assert s["max_tokens"] == POLICY["max_tokens"] >= s["largest_output"]
        assert s["requests"] == sum(s["stops"].values()) <= POLICY["per_session"]
        assert s["tokens"] == sum(s[k] for k in FIELDS)
        assert s["detected"] == len(s["faults_detected"]) <= s["available"]
        assert not s["qualified"] or (
            s["behavior"]
            and s["new_tests_green"]
            and s["reference_green"]
            and not s["unexpected"]
            and s["session_end"] == "submitted"
            and (s["historical"] or s["detected"])
        )
        if s["arm"] == "B":
            assert s["recall"]["sha256"] == f["retest"]["recalls"][s["slot"]]
        else:
            assert not s["recall"]
    assert data["synthetic"]["requests"] == 0
    for k in (*FIELDS, "requests", "tokens", "peak_nano_usd", "estimated_nano_usd"):
        assert data["all_calls"][k] == sum(s[k] for s in rows)
    assert data["all_calls"]["peak_nano_usd"] <= POLICY["nano_usd"]
    assert data["all_calls"]["requests"] <= POLICY["calls"]
    before = read(G / "results.json")["sessions"][:4]
    assert [(s["slot"], s["q"], s["arm"]) for s in before] == [
        (s["slot"], s["q"], s["arm"]) for s in rows
    ]
    for name, sample in (("original", before), ("expanded", rows)):
        by_arm = summarize(sample)
        for arm in ("A", "B"):
            print(
                name,
                arm,
                {
                    k: by_arm[arm][k]
                    for k in (
                        "submitted",
                        "qualified",
                        "detected",
                        "available",
                        "observable_tasks",
                        "measured_rework",
                        "tokens",
                    )
                },
            )
        print("both submitted", by_arm["pairs"]["submitted"])
    return data


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in (["--recorded"], ["--evidence"]):
        sys.exit("Use --recorded or --evidence with assertions enabled")
    result = recorded()
    if sys.argv[1] == "--evidence":
        assert measurement() == result == read(W / "results.json")
        print("Private usage, receipts, recall, grades and exported totals agree.")
    else:
        print("Recorded comparison only. No model or Django rerun.")
