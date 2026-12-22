"""Counterexamples for the predeclared endpoints. Contains no agent data."""

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "g9_metrics", Path(__file__).with_name("metrics.py")
)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def row(version, status="failure", kind="test", second=1):
    return dict(
        production={"file": version} if version else {},
        tests={"tests/test_probe.py": "green"},
        kind=kind,
        log="example",
        outcomes={"probe": status},
        exit=int(status != "passed"),
        end=second * 10**9,
    )


def test_frozen_rework_requires_a_changed_production_revision():
    seen = [
        row(None),
        row("new", kind="before"),
        row("new", kind="ruff"),
        row("new"),
        row("new"),
        row("new", "passed"),
    ]
    assert not m.rework(seen, {"file": "new"})
    assert len(m.rework(seen, {"file": "replacement"})) == 1
    assert len(m.rework(seen + [row("replacement")], {"file": "new"})) == 2
    assert not m.rework(seen[:3], {"file": "replacement"})
    assert not m.rework([row("new", "error")], {})
    assert len(m.rework([row("new", "error")], {}, broad=True)) == 1


def test_first_red_and_green_have_to_match_replayed_case_and_test_bytes():
    initial = row(None, "error")
    stale = row(None, "failure", second=2)
    stale["tests"] = {"tests/test_probe.py": "older"}
    before = row("new", kind="before", second=3)
    passed = row("new", "passed", second=4)
    rows = [initial, stale, before, passed]
    record = dict(
        time=5 * 10**9, seconds=5, tests=passed["tests"], production=passed["production"]
    )
    extra = dict(start=before, candidate=passed)
    result = m.timings(0, None, rows, record, [], extra)
    assert result["first_test"] == 2
    assert result["first_red"] == result["first_discriminating"] == 3
    assert result["first_green"] == 4
    assert result["receipt"] is None
    extra["candidate"] = before
    assert m.timings(0, None, rows, record, [], extra)["first_discriminating"] is None


def test_qualified_is_the_intersection_of_requirements():
    d = dict(production={"a": "v"}, scope=[], seconds=1200)
    grade = dict(automated_pass=True)
    assert m.qualified(d, grade, [])
    assert not m.qualified(d | {"seconds": 1200.1}, grade, [])
    assert not m.qualified(d | {"scope": ["altered"]}, grade, [])
    assert not m.qualified(d | {"production": {}}, grade, [])
    assert not m.qualified(d, grade, ["explicit violation"])
    assert not m.qualified(d, dict(automated_pass=False), [])
    assert m.qualified(d, grade, None) is None
    assert m.qualified(d, dict(requires_attribution=True), []) is None


def test_paired_denominator_and_cost_direction():
    costs = {
        name: None
        for name in (
            "locate",
            "first_test",
            "first_discriminating",
            "read",
            "self_tests",
            "receipt",
            "other_before_delivery",
        )
    }
    rows = [
        dict(
            case=f"D{i:02}",
            arm=label,
            qualified=i < (8 if label == "A" else 9),
            seconds=costs
            | dict.fromkeys(("delivery", "observed"), i + (3 if label == "A" else 2)),
            tests=dict(rework=0, rework_broad=0),
        )
        for label in "AB"
        for i in range(12)
    ]
    result = m.paired(rows)
    assert result["net_pp"] == 8.33
    assert len(result["paired"]["both"]) == 8
    assert result["paired"]["B_only"] == ["D08"]
    assert result["arms"]["A"]["failed_seconds"] == sum(range(11, 15))
    assert result["both_passed_delta_B_minus_A"]["delivery"] == dict(pairs=8, median=-1)
    assert result["both_passed_delta_B_minus_A"]["read"] == dict(pairs=0, median=None)
    rows[0]["qualified"] = None
    assert m.paired(rows)["net_pp"] is None
    rows[0]["seconds"] = m.timings(None, None, [], None, [], {})
    rows[0]["tests"] = dict(rework=None, rework_broad=None)
    reduced = m.paired(rows)["arms"]["A"]
    assert reduced["n"] == 12
    assert reduced["observed"] == reduced["rework_observed"] == 11
    assert reduced["timed"] == 11 and reduced["unavailable"] == 1


def test_unsubmitted_and_infrastructure_are_distinct():
    assert m.qualified(None, None, []) is False
    assert m.qualified({}, None, [], fault="candidate") is False
    assert m.qualified(None, None, [], fault="infrastructure") is None
    rows = [row("first"), row("second")]
    blank = dict(start={"outcomes": {}, "exit": None}, candidate={"outcomes": {}, "exit": None})
    result = m.timings(0, None, rows, None, [], blank, stopped_ns=9 * 10**9)
    assert result["observed"] == 9 and result["delivery"] is None
    assert m.test_metrics(rows, None, [], [], blank)["rework"] == 1


def test_missing_clocks_keep_all_pairs():
    assert m.timings(10, None, [], None, [], {})["observed"] is None
    assert m.timings(None, None, [], None, [dict(end=22)], {})["observed"] is None
    blank = dict(
        seconds=m.timings(None, None, [], None, [], {}),
        tests=dict(rework=None, rework_broad=None),
        qualified=None,
    )
    missing = m.paired(
        [dict(case=str(i), arm=label, **blank) for i in range(12) for label in "AB"]
    )
    assert len(missing["paired"]["unknown"]) == 12
    assert missing["net_pp"] is None
    assert missing["arms"]["A"]["observed_seconds"] is None
    assert missing["arms"]["B"]["rework"] is None


def test_independent_failure_precedes_unattributed_result():
    record = dict(production={"patch": "digest"}, scope=[], seconds=110.0)
    grade = {"requires_attribution": True}
    assert m.qualified(record, grade, None) is None
    assert m.qualified(record | {"seconds": 1201}, grade, None) is False
    assert m.qualified(record | {"scope": ["outside"]}, grade, []) is False
    assert m.qualified(record, grade, ["confirmed violation"]) is False
    assert m.qualified(record, dict(automated_pass=False), None) is False
    assert m.qualified(record, grade, None, fault="infrastructure") is None
