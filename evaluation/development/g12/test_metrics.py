"""Counterexamples for the predeclared endpoints. Contains no agent data."""

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "g12_metrics", Path(__file__).with_name("metrics.py")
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
    d = dict(production={"a": "v"}, scope=[], seconds=1500)
    grade = dict(automated_pass=True)
    assert m.qualified(d, grade, [])
    assert not m.qualified(d | {"seconds": 1500.1}, grade, [])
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
    order = [(("H" if i < 6 else "X") + str(i), "AB"[i % 2]) for i in range(12)]
    overlap = {q: {"old_snapshots_containing_reference": []} for q, _ in order}
    trials = [
        dict(
            case=q,
            arm=arm,
            qualified=None if q == "H1" else (q == "H4" and arm == "B"),
            seconds=m.timings(None, None, [], None, [], {}),
            tests=dict(rework=None, rework_broad=None),
        )
        for q, _ in order
        for arm in "AB"
    ]
    assert m.paired(trials)["net_pp"] is None
    subsets = m.sensitivity(trials, overlap, order)
    assert subsets["X"]["net_pp"] == 0
    assert subsets["H"]["arms"]["B"]["n"] == 6
    assert subsets["A_first"]["net_pp"] == 16.67
    assert subsets["B_first"]["paired"]["unknown"] == ["H1"]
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
    assert m.qualified(record | {"seconds": 1501}, grade, None) is False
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


def scoring_sample():
    run = operation()
    path = "tests/test_probe.py"
    src = dict(path=path, symbol="test_item", content_sha256="digest")
    target = dict(
        key="probe",
        test=src,
        expected_cases=[m.sha256(k.encode()).hexdigest() for k in run["outcomes"]],
    )
    prod = {"app.py": "new"}
    tests = {path: "digest"}
    delivery = dict(
        production=prod,
        tests=tests,
        scope=[],
        files=prod | tests,
        check_scope=run["check_scope"],
    )
    return [target], run | dict(xml_sha="xml", files=delivery["files"]), delivery


def test_minimum_requires_last_matching_command_and_complete_current_inventory():
    targets, r, d = scoring_sample()

    def check(*runs):
        return m.minimum_coverage(targets, runs, d)

    assert check(r)["all_green"]
    for kind in ("handoff", "before", "ruff"):
        assert check(r | dict(kind=kind))["ran"] == 0
    assert check(r, r | dict(exit=1))["ran"] == 2
    assert not check(r, r | dict(exit=1))["all_green"]
    for changed in [
        dict(exit=124),
        dict(xml_sha=None),
        dict(tested_files={"tests/test_probe.py": "other"}),
        dict(files=r["files"] | {"more.py": "new"}),
        dict(check_scope=operation(env="other")["check_scope"]),
    ]:
        assert check(r, r | changed)["ran"] == 0
    assert check(r, r | dict(selectors=["tests/unrelated.py"], outcomes={}, exit=2))[
        "all_green"
    ]
    assert (
        check(r, r | dict(selectors=["tests/test_probe.py::test_item"], outcomes={}, exit=2))[
            "green"
        ]
        == 0
    )
    assert not m.minimum_coverage(targets, [r], None)["ran"]
    assert not m.minimum_coverage(targets, [r], d | dict(production={}))["ran"]


def test_no_union_of_partial_results_or_credit_for_skips_and_unexpected_instances():
    targets, r, d = scoring_sample()
    a, b = list(r["outcomes"])

    def score(*parts):
        return m.minimum_coverage(targets, [r | dict(outcomes=part) for part in parts], d)

    mixed = score({a: "passed"}, {b: "passed"})
    assert mixed["ran"] == 1 and mixed["green"] == 0
    for value in ("duplicate", "skipped", "error"):
        data = score({a: value, b: "passed"})
        assert data["ran"] == 1 and not data["all_ran"] and not data["all_green"]
    assert score(r["outcomes"] | {a + "[more]": "passed"})["green"] == 0
    bad = score({a: "failure", b: "passed"})
    assert bad["ran"] == 2 and bad["failed"] == 1 and not bad["all_green"]


def test_detection_requires_portable_self_test_actual_run_and_stable_case_identity():
    _, r, d = scoring_sample()
    a, b = list(r["outcomes"])
    correct = dict(outcomes=r["outcomes"], exit=0)
    failed = dict(outcomes={a: "failure", b: "passed"}, exit=1)

    def evaluate(runs, ref=correct, mutant=failed):
        return m.detection(d, runs, correct, ref, {"gap": mutant, "other": correct})

    assert evaluate([r])["catches"] == dict(gap=[a], other=[])
    assert evaluate([r])["detected"] == 1
    for row in [
        r | dict(kind="before"),
        r | dict(files={}),
        r | dict(exit=1),
        r | dict(xml_sha=None),
    ]:
        assert not evaluate([row])["gap"]
    assert not evaluate([r], ref=failed)["gap"]
    assert not evaluate([r], mutant=dict(exit=1, outcomes={a: "failure"}))["gap"]
    assert not evaluate([r], mutant=dict(exit=1, outcomes={a: "failure", b: "error"}))["gap"]
    assert not evaluate([r, r | dict(outcomes={}, exit=124)])["gap"]
    assert not evaluate([])["gap"]


def test_no_credit_for_a_passive_entry_suggestion():
    choices = {"a.py": ["Policy.run"]}
    shown = {"path": "a.py", "symbol": "Policy.run"}
    plans = [dict(reason="read", handoff=dict(navigation=dict(entries=[shown])))]
    assert not m.location(choices, None, plans)["matched"]
    location = {"symbol": "Policy.run", "file": "a.py"}
    other = m.location(choices, location | dict(symbol="Other.run"), plans)
    assert not other["matched"] and not other["confirm_suggestion"]
    assert m.location(choices, location, plans)["confirm_suggestion"]
    assert m.location(choices, location, [])["matched"]
    assert not m.location(choices, location | dict(file="b.py"), plans)["matched"]
    assert not m.location(choices, location | dict(symbol="check"), plans)["matched"]


def test_missing_submission_and_missing_replay_keep_frozen_denominators():
    targets, r, d = scoring_sample()
    faults = {"gap", "limit", "order"}
    missed = m.absent_replay(faults, None)
    assert missed["total"] == 3 and missed["detected"] == 0 and missed["gap"] is False
    assert m.absent_replay(faults, None, infrastructure=True)["unavailable"]
    blocked = m.absent_replay(faults, d)
    assert blocked["gap"] is None and blocked["detected"] is None and blocked["total"] == 3
    blank = dict(start={"outcomes": {}, "exit": None}, candidate={"outcomes": {}, "exit": None})
    arms = []
    for x in ("A", "B"):
        for i in range(2):
            arms.append(
                dict(
                    case=str(i),
                    arm=x,
                    qualified=False,
                    minimum=m.minimum_coverage(targets, [], None),
                    entry=m.location({}, None, []),
                    seconds=m.timings(None, None, [], None, [], {}),
                    verification={"repeats": m.repeated_checks([])},
                    tests=m.test_metrics([], None, [], [], blank),
                    boundaries=blocked if x == "B" and i == 0 else missed,
                    assertions=blocked if x == "B" and i == 0 else missed,
                )
            )
    score = m.measures(arms)
    for arm in score["arms"].values():
        assert arm["boundaries"]["gap_total"] == 2 and arm["boundaries"]["total"] == 6
        assert arm["minimum"]["expected"] == 4 and not arm["minimum"]["ran"]
    assert score["arms"]["B"]["boundaries"]["missing_faults"] == 3
    assert score["paired_delta_B_minus_A"]["legacy_gap"]["pairs"] == 1
    assert score["paired_delta_B_minus_A"]["gap"]["pairs"] == 1


def test_assertions_must_pass_two_controls_and_fail_for_a_concrete_assertion():
    _, r, d = scoring_sample()
    a, b = list(r["outcomes"])
    correct = dict(outcomes=r["outcomes"], exit=0, assertions=[])
    faulty = dict(outcomes={a: "failure", b: "passed"}, exit=1, assertions=[a])
    other = dict(outcomes={a: "passed", b: "failure"}, exit=1, assertions=[b])

    def run(rows, ref=correct, alternate=correct, negative=faulty):
        return m.assertion_effect(
            d, rows, correct, ref, alternate, {"gap": negative, "other": other}
        )

    good = run([r])
    assert good["detected"] == 2 and good["gap"] and len(good["eligible"]) == 2
    assert not run([r], alternate=faulty)["gap"]
    assert not run([r], ref=faulty)["gap"]
    keep = run([r], ref=other)
    assert keep["disagreements"] == [b] and keep["eligible"] == [a] and keep["gap"]
    assert not run([r], negative=faulty | {"assertions": []})["gap"]
    assert not run([r], negative=faulty | {"exit": 124})["gap"]
    assert not run([r], negative=faulty | {"outcomes": {a: "failure"}})["gap"]
    for status in ("error", "duplicate", "skipped"):
        incomplete = faulty | {"outcomes": {a: "failure", b: status}}
        assert not run([r], negative=incomplete)["gap"]
        assert not run([r], alternate=incomplete)["gap"]
    assert not run([r, r | dict(exit=1)])["gap"]
    assert not run([r | dict(check_scope={})])["gap"]
    assert not run([r | dict(files={})])["gap"]
    assert not run([r | dict(kind="before")])["gap"]
    assert not run([])["gap"]


def test_assertions_keep_missing_controls_and_absent_tests_in_denominator():
    empty = {"outcomes": {}, "exit": None}
    rows = []
    for arm in "AB":
        blank = m.assertion_effect(
            None,
            [],
            empty,
            empty,
            empty,
            {"gap": empty, "other": empty},
            unavailable=arm == "B",
        )
        assert blank["total"] == 2 and blank["compared"] == []
        assert blank["gap"] is (None if arm == "B" else False)
        rows.append(dict(arm=arm, assertions=blank))
    scores = m.assertions_summary(rows)
    assert scores["A"]["total"] == scores["B"]["total"] == 2
    assert scores["B"]["unavailable"] == 1 and scores["A"]["unavailable"] == 0


def test_coordinator_wait_is_excluded_from_developer_cost():
    r = dict(time=10 * 10**9, seconds=10)
    events = [
        dict(name=s, seconds=2, end=n * 10**9, exit=0)
        for s, n in [("read", 4), ("seal", 11), ("writeback", 24), ("receipt", 26)]
    ]
    extra = dict(start=dict(outcomes={}), candidate=dict(outcomes={}))
    out = m.timings(0, None, [], r, events, extra)
    assert out["delivery"] == 10 and out["receipt"] == 26 and out["read"] == 2
    assert out["write_and_confirm"] == 4 and out["other_before_delivery"] == 8


def test_review_difference_credit_needs_the_exact_final_fault_detecting_instance():
    delivery = dict(check_scope="final", tests={"tests/test_flow.py": "sha"})
    name = "tests.test_flow::test_side[value]"
    score = dict(catches={"gap": [name]})
    loc = dict(path="tests/test_flow.py", symbol="test_side", content_sha256="sha")
    note = dict(
        step="REVIEW_DIFFERENCE", test=loc, changed_cases=[m.sha256(name.encode()).hexdigest()]
    )
    plan = dict(request={"scope": "final"}, handoff=dict(lessons=[dict(assertions=[note])]))
    use = m.lesson_use([plan, plan], delivery, score)
    assert use == dict(
        steps={"REVIEW_DIFFERENCE": 2},
        examples=0,
        linked=1,
        final_differences=1,
        confirmed_gap_cases=1,
    )
    for fail in ["tests.test_flow::test_side[other]", "tests.test_flow::test_other[value]"]:
        assert not m.lesson_use([plan], delivery, dict(catches={"gap": [fail]}))[
            "confirmed_gap_cases"
        ]
    for stale in [
        None,
        delivery | {"check_scope": "old"},
        delivery | {"tests": {"tests/test_flow.py": "x"}},
    ]:
        assert not m.lesson_use([plan], stale, score)["final_differences"]
    assert m.lesson_use([], delivery, score)["linked"] == 0
