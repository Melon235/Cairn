"""Read-only post-run audit of published G12 rows, paired scores and tabulated data.

The immutable freeze defines the metrics. This audit cannot regrade patches, validate
a manual decision or replace the private JUnit, host and receipt audit.
"""

import csv
import re
import sys
from collections import Counter
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import check_freeze  # noqa: E402
import history  # noqa: E402
import metrics  # noqa: E402


def check_row(row, inventory, contract):
    coverage = row["minimum"]
    nodes = coverage["nodes"]
    assert {k: v["expected"] for k, v in nodes.items()} == {
        t["key"]: len(t["expected_cases"]) for t in inventory
    }
    for node in nodes.values():
        assert 0 <= node["failed"] <= node["ran"] <= node["expected"]
        assert node["green"] == (node["expected"] if node["status"] == "passed" else 0)
        assert node["green"] + node["failed"] <= node["ran"]
    for key in ("expected", "ran", "failed", "green"):
        assert coverage[key] == sum(n[key] for n in nodes.values())
    for key in ("ran", "green"):
        assert coverage["all_" + key] is (coverage[key] == coverage["expected"])

    edge = row["boundaries"]
    assert edge["catches"].keys() == contract["controls"].keys() - {"equivalent"}
    assert edge["total"] == len(edge["catches"])
    if edge["unavailable"]:
        assert edge["gap"] is edge["detected"] is None and not any(edge["catches"].values())
    else:
        assert edge["gap"] is bool(edge["catches"]["gap"])
        assert edge["detected"] == sum(bool(v) for v in edge["catches"].values())
        if edge["detected"]:
            assert edge["portable"] and 0 < edge["eligible"] <= edge["recorded"]

    effect = row["assertions"]
    assert effect["total"] == edge["total"] == len(effect["catches"])
    assert effect["catches"].keys() == edge["catches"].keys()
    assert set(effect["compared"]) <= effect["catches"].keys()
    assert effect["recorded"] == edge["recorded"]
    assert len(set(effect["eligible"])) == len(effect["eligible"]) <= effect["recorded"]
    assert not set(effect["eligible"]).intersection(effect["disagreements"])
    assert len(effect["eligible"]) + len(effect["disagreements"]) <= effect["recorded"]
    for label, names in effect["catches"].items():
        if names:
            assert effect["comparable"] and label in effect["compared"]
            assert len(set(names)) == len(names) and set(names) <= set(effect["eligible"])
    if effect["available"]:
        assert effect["gap"] is bool(effect["catches"]["gap"])
        assert effect["detected"] == sum(bool(v) for v in effect["catches"].values())
    else:
        assert effect["gap"] is effect["detected"] is None and not any(
            effect["catches"].values()
        )

    use = row["guidance"]
    assert 0 <= use["confirmed_gap_cases"] <= use["final_differences"]
    if use["confirmed_gap_cases"]:
        assert effect["gap"] and use["linked"] and use["steps"]["REVIEW_DIFFERENCE"]
    if row["arm"] == "A":
        assert not any(use.values())
    fault = row["disposition"].get("fault")
    assert fault in (None, "infrastructure", "candidate")
    assert (row["qualified"] is None) == (fault == "infrastructure")
    if not row["submitted"]:
        assert row["delivery_sha256"] is row["seconds"]["delivery"] is None
        assert row["missing"] is row["broken"] is None
        assert not row["qualified"] and not coverage["ran"] and not any(row["closure"].values())
        assert (
            not row["report_accepted"]
            and row["history_use"] is row["seconds"]["receipt"] is None
        )
    else:
        assert re.fullmatch("[a-f0-9]{64}", row["delivery_sha256"])
        assert type(row["elapsed_ns"]) is int and row["elapsed_ns"] >= 0
        assert row["seconds"]["delivery"] == round(row["elapsed_ns"] / 1e9, 3)
        assert row["seconds"]["delivery"] is not None and row["host_calls"].get("seal")
        assert row["report_accepted"] == (row["history_use"] is not None)
        if row["closure"]["recovered"]:
            assert row["report_accepted"] and row["coordinator_calls"]["receipt"] > 0
            assert row["seconds"]["receipt"] >= row["seconds"]["delivery"]
        if row["closure"]["archive"]:
            assert row["closure"]["caught_up"] and row["closure"]["recovered"]
        if row["qualified"] is not None:
            assert row["qualified"] == bool(
                row["missing"] == row["broken"] == 0
                and row["production_files"]
                and row["elapsed_ns"] <= 1_500_000_000_000
                and not row["disposition"]["violations"]
                and fault is None
            )


def read_table(source):
    reader = csv.DictReader(source)
    columns = reader.fieldnames
    # The frozen tabulator writes a fixed 123-column paired export. DictReader alone
    # would silently discard duplicate column names or accept a truncated header.
    assert columns and len(columns) == len(set(columns)) == 123
    table = list(reader)
    assert all(None not in row and None not in row.values() for row in table)
    return table


def check_csv(rows, groups, table):
    assert len(table) == len(groups) == 12
    assert [r["case"] for r in table] == sorted(groups)
    for row in table:
        case = row["case"]
        assert row["pair"] == groups[case]
        for label, text in row.items():
            if label in ("case", "pair"):
                continue
            if label.endswith("_B_minus_A_s"):
                key = label.removesuffix("_B_minus_A_s")
                a, b = (rows[case, arm]["seconds"][key] for arm in "AB")
                value = round(b - a, 3) if None not in (a, b) else None
            else:
                key, arm = label.removesuffix("_s").rsplit("_", 1)
                trial = rows[case, arm]
                extra = {
                    "sources": trial["retrieval"].get("distinct_sources"),
                    "host_calls": sum(trial["host_calls"].values()),
                    "tools": sum(trial["tool_calls"].values()) if trial["tool_calls"] else None,
                }
                if label.endswith("_s"):
                    value = trial["seconds"][key]
                elif key in extra:
                    value = extra[key]
                elif key in trial["tests"]:
                    value = trial["tests"][key]
                elif key in trial["verification"]["repeats"]:
                    value = trial["verification"]["repeats"][key]
                elif key in trial:
                    value = trial[key]
                else:
                    topic, field = key.split("_", 1)
                    value = trial[topic][field]
            assert text == ("" if value is None else str(value)), (case, label)


def describe(rows):
    """Recompute the secondary export from public rows without solver metadata files."""

    def series(values):
        xs = [x for x in values if x is not None]
        return dict(
            n=len(xs),
            sum=round(sum(xs), 3) if xs else None,
            median=round(median(xs), 3) if xs else None,
        )

    def counts(values):
        return dict(sum((Counter(x) for x in values if x), Counter()))

    def fields(section, names):
        return {k: series(r[section][k] for r in rows) for k in names}

    checks = [r["tests"] for r in rows]
    retrieval = [r["retrieval"] for r in rows]
    closure = [r["closure"] for r in rows]
    return dict(
        n=len(rows),
        qualified=sum(r["qualified"] is True for r in rows),
        unjudged=sum(r["qualified"] is None for r in rows),
        minimum=fields("minimum", ("ran", "green", "failed", "expected", "all_green")),
        legacy_gap=series(r["boundaries"]["gap"] for r in rows),
        gap=series(r["assertions"]["gap"] for r in rows),
        caught=series(r["assertions"]["detected"] for r in rows),
        legacy_caught=series(r["boundaries"]["detected"] for r in rows),
        matched=series(r["entry"]["matched"] for r in rows),
        location_matching=sum(r["seconds"]["location_changed"] is True for r in rows),
        time=fields("seconds", rows[0]["seconds"].keys() - {"location_changed"}),
        timed_failure=series(r["seconds"]["observed"] for r in rows if r["qualified"] is False),
        self_tests=fields(
            "tests",
            (
                "rework",
                "rework_broad",
                "tests",
                "before",
                "pytest_failures",
                "nonzero",
                "lint",
                "history",
                "history_seen",
                "history_final",
                "history_final_failures",
                "handed_off",
                "handoff_distinct_rerun",
                "handoff_repeated",
                "added_red_green",
            ),
        ),
        added_any=sum(t["added_red_green"] > 0 for t in checks),
        new_counts=counts(t["added_candidate_counts"] for t in checks),
        tests_passed=sum(t["added_candidate_exit"] == 0 for t in checks),
        actual_history_any=sum(t["history_seen"] > 0 for t in checks),
        actual_history_final=sum(t["history_final"] > 0 for t in checks),
        actual_history_all=sum(t["history_final"] == t["history"] for t in checks),
        declared_history=dict(
            Counter("NO_REPORT" if r["history_use"] is None else r["history_use"] for r in rows)
        ),
        host=counts(r["host_calls"] for r in rows),
        mcp=counts(ret["calls"] for ret in retrieval),
        distinct_sources=series(ret["distinct_sources"] for ret in retrieval),
        parents=series(ret["parents"] for ret in retrieval),
        queries={
            k: sum(bool(ret[k]) for ret in retrieval)
            for k in (
                "bge",
                "cold",
                "dense_hits",
                "bm25_hits",
                "complete",
                "lesson_in_context",
                "lesson_in_ranked",
                "wiki_in_ranked",
                "lesson_wiki_in_ranked",
                "version_read",
            )
        },
        ranking_ms=series(ret.get("timing_ms", {}).get("ranking_ms") for ret in retrieval),
        lookup_ms=series(ret.get("timing_ms", {}).get("total_ms") for ret in retrieval),
        repeated=counts(r["verification"]["repeats"] for r in rows),
        planning_calls=counts(r["verification"]["planning_calls"] for r in rows),
        decisions=counts(r["verification"]["decisions"] for r in rows),
        issued_receipts={
            k: sum(c[k] for c in closure) for k in ("recovered", "caught_up", "archive")
        },
        reports=counts(c.get("checks") for c in closure),
        preparation=fields("retrieval", ("seed_seconds", "index_seconds", "documents")),
        external_seconds=fields("external_seconds", rows[0]["external_seconds"]),
        archive=series(c.get("archive_seconds") for c in closure),
        sync=series(c.get("sync_seconds") for c in closure),
        reused=series(c.get("reused") for c in closure),
        usage=dict(
            covered=sum(bool(r["usage"]) for r in rows),
            tools=counts(r["tool_calls"] for r in rows),
            tokens=counts(r["usage"] for r in rows),
        ),
    )


def accepted_differences(rows, both):
    selected = [r for r in rows if r["case"] in both]
    if not selected:
        return {
            k: dict(n=0, median=None, total=None, A_faster=0, B_faster=0, ties=0)
            for k in (
                "locate",
                "first_test",
                "first_discriminating",
                "delivery",
                "receipt",
                "read",
                "self_tests",
                "other_before_delivery",
            )
        }
    measures = metrics.measures(selected)
    deltas = measures["paired_delta_B_minus_A"]
    return {
        k: dict(
            n=d["pairs"],
            median=d["median"],
            total=d["total"],
            A_faster=d["higher"],
            B_faster=d["lower"],
            ties=d["equal"],
        )
        for k, d in deltas.items()
        if k in measures["arms"]["A"]["seconds"]
    }


def check(result, summary, table):
    trials = result["trials"]
    order = history.read("order.json")
    inventory = history.read("minimum.json")
    calibration = history.read("calibration.json")
    assert [(r["case"], r["arm"]) for r in trials] == [
        (i, a) for i, first in order for a in (first, "B" if first == "A" else "A")
    ]
    rows = {(r["case"], r["arm"]): r for r in trials}
    assert len(rows) == len(trials) == 24
    for (ident, _), row in rows.items():
        check_row(row, inventory[ident], calibration[ident])
    aggregate = metrics.paired(trials)
    assert aggregate == result["aggregate"]
    assert bool(aggregate["paired"]["unknown"]) == (aggregate["net_pp"] is None)
    assert metrics.measures(trials) == result["overall"] == summary["overall"]
    assert result["sensitivity"] == metrics.sensitivity(
        trials, history.read("sample.json")["overlap"], order
    )
    both = aggregate["paired"]["both"]
    parts = {p: [r for r in trials if r["case"].startswith(p)] for p in "HX"}
    assert result["measures"] == {key: metrics.measures(rs) for key, rs in parts.items()}

    def by_arm(sample):
        return {a: describe([r for r in sample if r["arm"] == a]) for a in "AB"}

    assert summary == dict(
        arms=by_arm(trials),
        overall=result["overall"],
        subgroups=result["measures"],
        assertions=metrics.assertions_summary(trials),
        guidance=metrics.adoption(trials),
        both_pass=accepted_differences(trials, both),
        handover=accepted_differences(parts["H"], both),
        by_group={key: by_arm(rs) for key, rs in parts.items()},
    )
    for arm in "AB":
        group = [r for r in trials if r["arm"] == arm]
        assert sum(r["minimum"]["expected"] for r in group) == 68
        assert sum(r["boundaries"]["total"] for r in group) == 55
    assert result["assertions"] == summary["assertions"]
    assert result["guidance"] == summary["guidance"]
    groups = {i: name for name, ids in aggregate["paired"].items() for i in ids}
    check_csv(rows, groups, table)
    return aggregate


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    check_freeze.check()
    with (ROOT / "pairs.csv").open(encoding="utf-8", newline="") as f:
        data = check(history.read("results.json"), history.read("summary.json"), read_table(f))
    print("24 task rows, frozen metrics, full summary and pair cells verified.")
    print("Pairs", data["paired"], "net percentage points", data["net_pp"])
