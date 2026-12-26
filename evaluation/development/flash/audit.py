"""Recompute the published *offline* counts. Never marks a live trial or human review passed."""

import argparse
import csv
import hashlib
import json
import re
import statistics
from collections import Counter, defaultdict
from itertools import pairwise, product
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUTPUT = HERE / "evidence"
LABEL_SHA = "035a9a2f4fa5546e34466479910cbc02d64fd2829695b469f326f499fb7697ef"


def read(name, base=OUTPUT):
    return json.loads((base / name).read_bytes())


def check_rows(logs):
    # TAP has a '# ' diagnostic prefix. Pytest -qs interleaves progress dots.
    data = defaultdict(list)
    for path in logs:
        for line in path.read_text().splitlines():
            text = line.lstrip(".# ")
            if text.startswith('{"gate"'):
                row = json.loads(text)
                data[row.pop("gate")].append(row)
    return dict(data)


def checks(data):
    """Recheck measured data against the frozen matrices instead of copying summary totals."""
    assert {k: len(rows) for k, rows in data.items()} == {
        "E02": 20,
        "E03": 1,
        "E04": 12,
        "E05": 32,
        "E06": 30,
        "E07": 60,
        "E09": 36,
        "E10": 8,
        "E11": 32,
        "E12": 50,
        "E13": 33,
    }
    routes = [r for r in data["E02"] if "launch" in r]
    rejected = [r for r in data["E02"] if "rejected" in r]
    assert {(r["launch"], r["mode"]) for r in routes} == set(
        product(["installed", "temporary"], ["off", "shadow", "assist"])
    )
    for r in routes:
        assert r["requests"] == ["normal", "compaction", "normal"]
        assert r["models"] == ["deepseek-flash"] * 3
        assert not r["extensions"]
    denials = {r["rejected"] for r in rejected}
    assert len(denials) == 14
    assert {"session-log-deepseek", "plugin-package-inventory-deepseek"} <= denials
    assert all(
        r["sent"] == 0 and r["reason"] in {"FLASH_ROUTE_DENIED", "POLICY_UNSUPPORTED"}
        for r in rejected
    )
    assert data["E03"][0]["rankings"] == ["LOCAL_BM25"] * 20
    dynamic = read("verify.runtime-cases.json", HERE)["cases"]
    assert sorted(data["E04"], key=lambda r: r["id"]) == [
        dict(id=r["id"], stage=r["stage"], denied=r["expected_code"], extra_starts=0)
        for r in dynamic
    ]
    visible = [r for r in data["E05"] if "first" in r]
    assert {(r["lang"], r["mask"], r["cap"]) for r in visible} == set(
        product(["en", "zh"], range(4), [512, 2048, 3160])
    )
    assert {
        (r["lang"], r["overflow"])
        for r in data["E05"]
        if r.get("code") == "MANDATORY_CONTEXT_OVERFLOW"
    } == set(product(["en", "zh"], [512, 640, 768, 896]))
    for row in visible:
        assert (
            0 < row["first"] <= 4096 and 0 < row["change"] <= 256 and 0 < row["result"] <= 2048
        )
        assert row["grants"] + row["omitted"] == 8
    pairs = data["E06"]
    assert {(r["empty"], r["index"]) for r in pairs} == {
        (empty, i) for empty, n in [(True, 5), (False, 25)] for i in range(n)
    }
    assert sum(r["pressure"] for r in pairs) == 5
    assert all(
        r["off"] == r["shadow"]
        and len(r["off"]) == (3 if r["pressure"] else 1)
        and all(len(h) == 64 for h in r["off"])
        for r in pairs
    )
    labels = {}
    for line in (HERE / "predicates.jsonl").read_text().splitlines():
        row = json.loads(line)
        labels[row["predicate"], row["case_id"]] = row["status"]
    for row in data["E07"]:
        assert labels.pop((row["predicate"], row["case"])) == row["status"]
        if row["status"] != "UNKNOWN":
            assert row["evidence"] and all(len(h) == 64 for h in row["evidence"])
    assert not labels
    assert len({(r["variant"], r["change"]) for r in data["E09"]}) == 36
    assert sorted(Counter(r["change"] for r in data["E09"]).values()) == [3] * 12
    for r in data["E09"]:
        assert r["plan"] == r["full"] and r["impact"]["fresh"] == ["minimum"]
        assert r["impact"]["actions"]["minimum"] == "RECHECK"
    assert len({r["boundary"] for r in data["E10"]}) == 8
    assert all(r["kind"] == "DEVIATION" and r["control"] == 0 for r in data["E10"])
    positive = {
        "full",
        "fresh",
        "duplicate_key_source",
        "fresh_twin",
        "reverse",
        "recovered",
        "late_complete",
        "fresh_recovery",
    }
    assert len({r["case"] for r in data["E11"]}) == 32
    assert {r["case"] for r in data["E11"] if r["disposition"] == "CHECKED"} == positive
    for r in data["E11"]:
        assert r["minimum"] and all(
            (m["execution"] == "FULFILLED") == (r["case"] in positive) for m in r["minimum"]
        )
    assert len({(r["sequence"], r["iteration"]) for r in data["E12"]}) == 50
    assert sorted(Counter(r["sequence"] for r in data["E12"]).values()) == [5] * 10
    for r in data["E12"]:
        assert r["active"] == r["grants"] == 0 and 0 <= r["starts"] <= 2
        assert (r["disposition"] == "CHECKED") == (r["sequence"] in {"coalesced", "queued"})
    assert {r["approved"] for r in data["E13"] if "approved" in r} == {
        "single",
        "parametrized",
        "request_fixture",
        "mcp_inventory",
    }
    assert len({r["denied"] for r in data["E13"] if "denied" in r}) == 24
    assert Counter(r["status"] for r in data["E13"] if "test_sha256" in r) == {
        "failed": 1,
        "error": 2,
        "skipped": 2,
    }
    for r in data["E13"]:
        if "approved" in r:
            assert r["unchanged"] and r["disposition"] == "CHECKED" and len(r["artifact"]) == 64
        elif "denied" in r:
            assert r["unchanged"] and r["launches"] == 0 and r["reason"]
    return dict(
        scenarios=sum(len(rows) for rows in data.values()),
        max_bytes={k: max(r[k] for r in visible) for k in ["first", "change", "result"]},
        identical_request_pairs=sum(len(r["shadow"]) for r in pairs),
    )


def history(actual):
    versions = read("inventory.json", HERE)
    assert len({v["revision"] for v in versions}) == len(versions) == 106
    assert Counter(len(v["tools"]) for v in versions) == {8: 12, 9: 94}
    expected = {}
    for a, b in pairwise(versions):
        for name in ("tools", "change_capture", "memory_query", "context_get"):
            left = a["tools"] if name == "tools" else a["schemas"][name]
            right = b["tools"] if name == "tools" else b["schemas"][name]
            expected[a["revision"][:12], b["revision"][:12], name] = left != right
    with (OUTPUT / "replay.tsv").open() as f:
        counts = Counter()
        for row in csv.DictReader(f, delimiter="\t"):
            diff = expected.pop((row["before"], row["after"], row["facet"]))
            assert int(row["changed"]) == diff
            assert row["decision"] in {"REUSE", "REBIND", "RECHECK"}
            assert diff == (row["decision"] == "RECHECK")
            counts[row["decision"]] += 1
    assert not expected and counts == {"REUSE": 375, "REBIND": 40, "RECHECK": 5}
    cases = read("acceptance.json", HERE)["cases"]
    assert len(actual) == 24 and sum(not x["accepted"] for x in actual) == 4
    for case, seen in zip(cases, actual, strict=True):
        assert case["rev"] == seen["rev"] and case["input_hash"] == seen["input_hash"]
        assert case["observed"]["accept"] == seen["accepted"]
        if not seen["accepted"]:
            assert case["observed"]["reasons"][0]["loc"] == seen["error_location"]
    return dict(counts)


def timing(raw):
    delays = raw["deadlines"]
    assert len(delays) == 20 and {(r["family"], r["trial"]) for r in delays} == set(
        product(("metadata", "pytest"), range(1, 11))
    )
    for row in delays:
        assert row["limit"] == (3 if row["family"] == "metadata" else 30)
        assert 0 < row["normal_ms"] < row["limit"] * 1000
        assert 0 <= row["delay_ms"] < 50 and 0 <= row["cleanup_ms"] < 2000
    steps = raw["first_step"]
    assert [r["pair"] for r in steps] == list(range(-10, 100))
    for r in steps:
        assert round(r["assist"] - r["off"], 3) == r["added_ms"]
    obs = sorted(r["added_ms"] for r in steps[10:])
    assert statistics.median(obs) <= 500 and obs[94] <= 1200
    return dict(
        pairs=len(obs),
        median_ms=statistics.median(obs),
        p95_ms=obs[94],
        max_ms=obs[-1],
        max_cleanup_ms=max(r["cleanup_ms"] for r in delays),
    )


def calibration(current):
    assert hashlib.sha256((HERE / "calibration.json").read_bytes()).hexdigest() == LABEL_SHA
    labels = read("calibration.json", HERE)["rows"]
    assert len({r["id"] for r in labels}) == len(labels) == 40
    assert sorted(Counter(r["predicate"] for r in labels).values()) == [8] * 5
    for key in {r["predicate"] for r in labels}:
        assert Counter(r["truth"] for r in labels if r["predicate"] == key) == {
            "CONTRADICTED": 3,
            "VERIFIED": 3,
            "UNKNOWN": 2,
        }
    counts = []
    for batch in [read("calibration-initial.json"), current]:
        decisive = 0
        for ref, out in zip(labels, batch, strict=True):
            assert ref["id"] == out["id"] and ref["predicate"] == out["predicate"]
            assert ref["truth"] == out["expected"]
            if out["observed"] != "UNKNOWN":
                assert out["observed"] == ref["truth"] and out["evidence"]
                decisive += 1
            elif not counts and ref["truth"] != "UNKNOWN":
                assert ref["predicate"] in {"tool_set_equals", "schema_equals"}
        counts.append(decisive)
    assert counts[0] == 18 and counts[1] >= 27
    return dict(first=counts[0], transport_fixed=counts[1], insufficient=10, incorrect=0)


def loopback(rows):
    """Count only scripted sessions, in the frozen order, with a result for each arm."""
    tasks = read("manifest.json", HERE / "pilot")["tasks"]
    assert len({q["id"] for q in tasks}) == len(tasks) == 36
    empty = hashlib.sha256(b"[]").hexdigest()
    schedule = [(q, arm) for q in tasks for arm in q["order"]]
    for row, (q, arm) in zip(rows, schedule, strict=True):
        dynamic = q["minimum"] != empty
        repair = q["kind"] == "repair"
        assert q["order"] in {"AG", "GA"}
        assert row["script"] == q["id"] and row["arm"] == arm
        assert row["entry"] is True and row["citation"] is q["cite_required"]
        assert row["reference"] == q["answer"]
        assert row["before"] == ("BLOCKED" if repair else q["answer"])
        blocked = dynamic and q["answer"] == "NO"
        assert row["expected"] == ("BLOCKED" if blocked else "CHECKED")
        assert row["sent"] == 2 + dynamic + repair
        assert 0 < row["first_bytes"] <= 4096
    assert sum(r["sent"] for r in rows) == 240
    return dict(scripted_sessions=len(rows), scripted_requests=240)


def verify(observation=read):
    rows = observation("delivery.json")
    assert [r["trial"] for r in rows] == list(range(20))
    assert all(
        r["requests"] == 6
        and r["cited"] == r["stale_rejected"] == 1
        and r["disposition"] == "BLOCKED"
        and r["delivered"] == [3, 6]
        and r["measured"] == list(range(1, 7))
        and r["observations"] == [["VERIFIED"], ["CONTRADICTED"]]
        and len(r["returned_bytes"]) == 2
        and 0 < min(r["returned_bytes"]) <= max(r["returned_bytes"]) <= 2048
        and len(r["displayed_bytes"]) == 2
        and 0 < r["displayed_bytes"][0] <= 4096
        and 0 < r["displayed_bytes"][1] <= 256
        for r in rows
    )
    assert Counter(r["launch"] for r in rows) == {"temporary": 10, "installed": 10}
    ablation = observation("ablation.json")
    assert ablation["refresh"] == "RECHECK"
    arms = ablation["arms"]
    assert set(arms) == {"base", "base_refresh", "current", "current_refresh"}
    for key, arm in arms.items():
        assert arm["total"] == 12 and arm["wrong_accept"] == arm["wrong_reject"] == 0
        assert arm["correct"] == (12 if key.startswith("current") else 0)
        assert arm["unknown"] == 12 - arm["correct"]
        assert arm["recheck_warning"] == (12 if key.endswith("refresh") else 0)
        assert arm["old_accept_corrected"] == (4 if key.startswith("current") else 0)
    result = dict(
        controls=checks(observation("checks.json")),
        history=history(observation("acceptance.json")),
        timing=timing(observation("timings.json")),
        delivery=len(rows),
        calibration=calibration(observation("calibration.json")),
        loopback=loopback(observation("loopback.json")),
    )
    if observation is read:
        assert result["calibration"]["transport_fixed"] == 30
    return result


def recount(host, facts):
    """Check one new run without silently filling a missing measurement from the archive."""
    text = host.read_text()
    summary = re.compile(r"^(\d+) passed(?:, 2 deselected)? in ", re.M)
    suites = [int(n) for n in summary.findall(text)]
    node = [int(n) for n in re.findall(r"^# pass (\d+)$", text, re.M)]
    assert suites[0] >= 412 and suites[1] >= 166
    # Keep the original transcript recountable. A current run must include
    # the full answer suite and cancellation of both worker protocols.
    if "dsh_product_case.py" in text or node[0] >= 180:
        assert suites[2:] == [5, 3, 56, 14, 33, 2, 1, 8, 36, 40, 10]
        assert node[0] >= 180
    elif "test-dsh-answers" in text or "dsh_answer_case.py" in text or node[0] >= 172:
        assert suites[2:] == [5, 3, 54, 14, 33, 2, 1, 7, 36]
        assert node[0] >= 172
    else:
        assert suites[2:] == [5, 3, 54, 33, 2, 1, 6, 36]
    assert len(node) == 2 and node[0] >= 156 and node[1] == 3
    for name in ("fail", "skipped", "cancelled", "todo"):
        assert re.findall(rf"^# {name} (\d+)$", text, re.M) == ["0", "0"]
    assert summary.findall(facts.read_text()) == (["156"] if node[0] >= 180 else ["155"])
    rows = []
    for line in text.splitlines():
        line = line.lstrip(".")
        if line.startswith('{"'):
            rows.append(json.loads(line))
    assert [r for r in rows if "TN" in r] == [dict(TN=415, TP=5, current=94, legacy=12)]
    # behavior.py emits one pretty-printed JSON array between the two probe suites.
    (start,) = re.finditer(r'^\[\s*\{\s*"rev":', text, re.M)
    acceptance, _ = json.JSONDecoder().raw_decode(text, start.start())
    (ablation,) = [r for r in rows if "arms" in r]
    observations = {
        "acceptance.json": acceptance,
        "checks.json": check_rows((host, facts)),
        "delivery.json": [r for r in rows if "cited" in r],
        "timings.json": {
            "first_step": [r for r in rows if "pair" in r],
            "deadlines": [r for r in rows if "family" in r],
        },
        "calibration.json": [r for r in rows if "predicate" in r and "observed" in r],
        "ablation.json": ablation,
        "loopback.json": [r for r in rows if "script" in r],
    }
    result = verify(observations.__getitem__)
    assert [r for r in rows if "pairs" in r] == [
        dict(
            pairs=100,
            warmups=10,
            median=result["timing"]["median_ms"],
            p95=result["timing"]["p95_ms"],
        )
    ]
    return dict(**result, pytest=suites, node=node)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Auditing requires Python assertions.")
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--logs", nargs="+", type=Path, help="Check fresh host and verdict logs only"
    )
    group.add_argument(
        "--full-run",
        nargs=2,
        type=Path,
        metavar=("HOST", "FACTS"),
        help="Recount every suite and the measurements from two complete offline logs",
    )
    args = parser.parse_args()
    if args.full_run:
        result = recount(*args.full_run)
    elif args.logs:
        result = checks(check_rows(args.logs))
    else:
        result = verify()
    print(json.dumps(result, indent=2))
