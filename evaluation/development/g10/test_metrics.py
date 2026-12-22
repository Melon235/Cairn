"""Counterexamples for the predeclared endpoints. Contains no agent data."""

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "g10_metrics", Path(__file__).with_name("metrics.py")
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


def test_descriptive_subsets_are_paired_and_selected_without_grades():
    order = [(str(i), "AB"[i % 2]) for i in range(12)]
    overlap = {
        q: {"old_snapshots_containing_reference": ["snapshot"] if int(q) < 4 else []}
        for q, _ in order
    }
    trials = [
        dict(
            case=q,
            arm=arm,
            qualified=None if q == "1" else (q == "4" and arm == "B"),
            seconds=m.timings(None, None, [], None, [], {}),
            tests=dict(rework=None, rework_broad=None),
        )
        for q, _ in order
        for arm in "AB"
    ]
    assert m.paired(trials)["net_pp"] is None
    subsets = m.sensitivity(trials, overlap, order)
    assert subsets["no_full_older_match"]["net_pp"] == 12.5
    assert subsets["no_full_older_match"]["arms"]["B"]["n"] == 8
    assert subsets["A_first"]["net_pp"] == 16.67
    assert subsets["B_first"]["paired"]["unknown"] == ["1"]
    assert subsets["B_first"]["net_pp"] is None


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


def operation(
    *,
    code="same",
    env="py",
    kind="test",
    path="tests/test_probe.py",
    nodes=None,
    exit=0,
    whole=True,
):
    counts = {"test_item[0]": "passed", "test_item[1]": "passed"} if nodes is None else nodes
    return dict(
        kind=kind,
        check_scope=dict(code_fingerprint=code, runtime_fingerprint=env),
        selectors=[path if whole else path + "::test_item"],
        tested_files={path: "digest"},
        exit=exit,
        outcomes={path[:-3].replace("/", ".") + "::" + k: v for k, v in counts.items()},
    )


def test_same_snapshot_and_last_completed_result_required():
    old = operation(kind="handoff")
    seen = m.repeated_checks(
        [
            operation(whole=False),
            operation(),
            operation(code="new"),
            operation(code="new", env="changed"),
        ],
        old,
    )
    assert seen == dict(
        executed=8,
        repeat_cases=4,
        repeat_from_handoff=2,
        repeat_from_session=2,
        repeat_commands=2,
        handoff_after_changes=4,
    )


def test_do_not_add_partial_passes_or_reuse_after_unknown_results():
    for middle in [
        operation(nodes={"test_item[1]": "passed"}),
        operation(nodes={"test_item[0]": "skipped", "test_item[1]": "passed"}),
        operation(nodes={}, exit=124),
        operation(nodes={}, exit=2, whole=False),
        operation(nodes={"test_item[0]": "failure"}, exit=1),
    ]:
        seen = m.repeated_checks([operation(), middle, operation()])
        assert seen["repeat_cases"] == seen["repeat_commands"] == 0


def test_new_cases_in_broad_run_are_not_an_all_repeat_command():
    first = operation(
        nodes={"test_item[0]": "passed", "test_item[1]": "passed", "test_other": "passed"}
    )
    seen = m.repeated_checks(
        [operation(kind="before"), operation(kind="ruff"), first], operation(kind="handoff")
    )
    assert seen["executed"] == 3 and seen["repeat_from_handoff"] == 2
    assert seen["repeat_commands"] == 0
    seen = m.repeated_checks([operation(), operation(path="tests/nested/test_probe.py")])
    assert seen["repeat_cases"] == 0


def test_failed_batch_never_covers_a_subsequent_run():
    bad = operation(
        exit=1,
        nodes={"test_item[0]": "passed", "test_item[1]": "passed", "test_gap": "failure"},
    )
    assert m.repeated_checks([bad, operation()])["repeat_cases"] == 0


def test_final_coverage_excludes_a_later_untracked_test_and_different_runtime():
    complete = operation()
    complete.update(production={"file": "v1"}, files={"file": "v1"}, log="pass")
    names = list(complete["outcomes"])
    extra = dict.fromkeys(("start", "candidate"), {"outcomes": {}, "exit": None})

    def count(rec):
        return m.test_metrics([complete], rec["production"], names, [], extra, delivery=rec)

    assert count(complete)["history_final"] == 2
    later = complete | dict(files={"file": "v1", "tests/test_other.py": "added"})
    assert count(later)["history_seen"] == 2 and count(later)["history_final"] == 0
    assert (
        count(complete | {"check_scope": operation(env="other")["check_scope"]})[
            "history_final"
        ]
        == 0
    )


def test_invalid_collection_supersedes_a_pass_inside_a_class():
    first = operation()
    first["outcomes"] = {"tests.test_probe.TestGroup::test_item": "passed"}
    for target in ("", "::TestGroup", "::TestGroup::test_item"):
        interrupted = operation(nodes={}, exit=124)
        interrupted["selectors"] = ["tests/test_probe.py" + target]
        assert m.repeated_checks([first, interrupted, first])["repeat_cases"] == 0
    unrelated = operation(nodes={}, exit=2, whole=False)
    assert m.repeated_checks([first, unrelated, first])["repeat_cases"] == 1
