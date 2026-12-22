"""Pre-registered paired endpoints. All timestamps are nanoseconds except fields named seconds."""

from collections import Counter
from hashlib import sha256
from statistics import median


def rounded(seconds):
    return None if seconds is None else round(seconds, 3)


def rework(rows, final, *, broad=False):
    """An observed red production revision followed by a different observed revision."""
    previous = None
    pending = []
    cycles = []
    tail = [] if final is None else [{"kind": "seal", "production": final}]
    for row in [*rows, *tail]:
        if row["kind"] not in {"test", "seal"}:
            continue
        revision = row["production"]
        if revision != previous:
            if pending:
                cycles.append(pending)
            pending = []
            previous = revision
        if not revision or row["kind"] == "seal":
            continue
        verdicts = row["outcomes"]
        failures = [key for key, value in verdicts.items() if value == "failure"]
        if failures or (broad and row["exit"] != 0):
            pending.append({"log": row["log"], "failed": failures})
    return cycles


def qualified(record, grade, violations, *, fault=None):
    """A missing submission counts against its arm unless infrastructure is unresolved."""
    if fault not in {None, "candidate", "infrastructure"}:
        raise ValueError(fault)
    if fault == "infrastructure":
        return None
    if record is None or fault == "candidate":
        return False
    if not record["production"] or record["seconds"] > 1500 or record["scope"] or violations:
        return False
    if grade is None or grade.get("requires_attribution"):
        return None
    if not grade["automated_pass"]:
        return False
    return True if violations is not None else None


def transitions(extra):
    start = extra["start"]["outcomes"]
    finish = extra["candidate"]["outcomes"]
    return sorted(
        name
        for name, state in start.items()
        if state == "failure" and finish.get(name) == "passed"
    )


def timings(start_ns, locate, rows, record, actions, extra, *, stopped_ns=None):
    def after(t):
        return rounded((t - start_ns) / 1e9)

    end = record["time"] if record else stopped_ns
    if end is None:
        end = max((a["end"] for a in actions), default=None)
    if start_ns is None or end is None:
        return dict.fromkeys(
            (
                "locate",
                "location_changed",
                "first_test",
                "first_red",
                "first_green",
                "first_discriminating",
                "delivery",
                "observed",
                "receipt",
                "read",
                "self_tests",
                "other_before_delivery",
                "write_and_confirm",
            )
        )
    elapsed = record["seconds"] if record else (end - start_ns) / 1e9
    active = [r for r in rows if r["kind"] in {"test", "before"}]
    credible = [
        r for r in active if set(r["outcomes"].values()).intersection({"failure", "passed"})
    ]
    targets = transitions(extra)
    first_red = first_green = None
    for row in active:
        if not record or row["tests"] != record["tests"]:
            continue
        outcomes = {k: row["outcomes"].get(k) for k in targets}
        if first_red is None and (row["kind"] == "before" or not row["production"]):
            if "failure" in outcomes.values():
                first_red = after(row["end"])
        if (
            first_green is None
            and row["kind"] == "test"
            and row["production"] == record["production"]
            and "passed" in outcomes.values()
        ):
            first_green = after(row["end"])
    checked = [t for t in (first_red, first_green) if t is not None]
    close = next((a["end"] for a in actions if a["name"] == "receipt" and a["exit"] == 0), None)
    until = [a for a in actions if a["end"] <= end]
    reads = sum(a["seconds"] for a in until if a["name"] in {"begin", "read", "plan"})
    self_tests = sum(a["seconds"] for a in until if a["name"] in {"test", "before", "ruff"})
    return dict(
        locate=rounded(locate["seconds"]) if locate else None,
        location_changed=locate["file"] in record["production"] if locate and record else None,
        first_test=after(credible[0]["end"]) if credible else None,
        first_red=first_red,
        first_green=first_green,
        first_discriminating=min(checked) if checked else None,
        delivery=rounded(record["seconds"]) if record else None,
        observed=rounded(elapsed),
        receipt=after(close) if close else None,
        read=rounded(reads),
        self_tests=rounded(self_tests),
        other_before_delivery=rounded(elapsed - reads - self_tests),
        write_and_confirm=rounded(
            sum(a["seconds"] for a in actions if a["name"] in {"writeback", "receipt"})
        ),
    )


def test_metrics(rows, final, history, handoff, extra, *, delivery=None):
    test = [r for r in rows if r["kind"] == "test"]
    executions = [
        (r["production"], k, status)
        for r in test
        for k, status in r["outcomes"].items()
        if status in {"failure", "passed"}
    ]
    actual = {k for _, k, _ in executions}
    final_status = {
        k: status
        for r in test
        if delivery
        and r["files"] == delivery["files"]
        and r["check_scope"] == delivery["check_scope"]
        for k, status in r["outcomes"].items()
        if status in {"failure", "passed"}
    }
    covered = set(final_status)
    extra_status = extra["candidate"]["outcomes"]
    return dict(
        rework=len(rework(rows, final)),
        rework_broad=len(rework(rows, final, broad=True)),
        tests=len(test),
        before=sum(r["kind"] == "before" for r in rows),
        pytest_failures=sum("failure" in r["outcomes"].values() for r in test),
        nonzero=sum(r["exit"] != 0 for r in test),
        lint=sum(r["kind"] == "ruff" for r in rows),
        history=len(history),
        history_seen=len(set(history) & actual),
        history_final=len(set(history) & covered),
        history_final_failures=sum(final_status.get(k) == "failure" for k in history),
        handed_off=len(handoff),
        handoff_distinct_rerun=len(set(handoff) & actual),
        handoff_repeated=sum(k in handoff for _, k, _ in executions),
        added_red_green=len(transitions(extra)),
        added_candidate_counts=dict(Counter(extra_status.values())),
        added_start_exit=extra["start"]["exit"],
        added_candidate_exit=extra["candidate"]["exit"],
    )


def selected(selector, node):
    """Does an explicit pytest path, class or method include this JUnit key?"""
    path, *parts = selector.split("::")
    module = path[:-3].replace("/", ".")
    owner, _, symbol = node.partition("::")
    if owner != module and not owner.startswith(module + "."):
        return False
    classes = owner[len(module) :].lstrip(".")
    full = ([*classes.split(".")] if classes else []) + [symbol]
    return parts == full[: len(parts)]


def repeated_checks(rows, handoff_row=None):
    """Only count a completed execution previously covered in an identical scope.

    A broad run supersedes any included nodes, even if it did not finish.
    A narrow rerun invalidates a wider successful result for that node only.
    Before, lint, collection errors, skipped cases and altered inputs earn no credit.
    """
    latest = {}
    counts = dict.fromkeys(
        (
            "executed",
            "repeat_cases",
            "repeat_from_handoff",
            "repeat_from_session",
            "repeat_commands",
            "handoff_after_changes",
        ),
        0,
    )
    initial = handoff_row["check_scope"] if handoff_row else None
    handed = set(handoff_row["outcomes"]) if handoff_row else set()
    for r in ([handoff_row] if handoff_row else []) + rows:
        if r["kind"] not in {"test", "handoff"}:
            continue
        current = r["check_scope"]
        assert current and r["tested_files"]
        results = {}
        # JUnit uses the path without .py, with dots, followed by ::test[parameter].
        for case, verdict in r["outcomes"].items():
            node = case.split("[", 1)[0]
            results.setdefault(node, {})[case] = verdict
        attempted = set(results)
        for selector in r["selectors"]:
            attempted.update(k for k in latest if selected(selector, k))
        prior_ok = 0
        count = 0
        for node in attempted:
            group = results.get(node, {})
            current_cases = {k for k, v in group.items() if v in ("passed", "failure")}
            previous = latest.pop(node, None)
            if r["kind"] == "test" and current_cases:
                count += len(current_cases)
                if initial and initial != current:
                    counts["handoff_after_changes"] += len(handed & current_cases)
                if (
                    previous
                    and previous[0] == current
                    and previous[1] == group.keys()
                    and current_cases == group.keys()
                ):
                    prior_ok += len(group)
                    counts["repeat_from_" + previous[2]] += len(group)
            if r["exit"] == 0 and group and set(group.values()) == {"passed"}:
                origin = "handoff" if r["kind"] == "handoff" else "session"
                latest[node] = (current, set(group), origin)
        counts["repeat_commands"] += int(
            0 < count == prior_ok == len(r["outcomes"]) and r["exit"] in (0, 1)
        )
        counts["repeat_cases"] += prior_ok
        counts["executed"] += count
    return counts


def paired(trials):
    """The primary endpoint always includes the full set, even when measurements are absent."""
    return _summarize(trials, 12)


def sensitivity(trials, overlap, order):
    """Predeclared subsets, defined solely by older snapshots and assignment order."""
    all_ids = {r["case"] for r in trials}
    assert all_ids == overlap.keys() == {q for q, _ in order}
    assert len(all_ids) == 12 and len(order) == 12
    fresh = {q for q, data in overlap.items() if not data["old_snapshots_containing_reference"]}
    assert fresh == all_ids
    groups = {}
    for group in "HX":
        keys = {q for q in all_ids if q.startswith(group)}
        groups[group] = _summarize([r for r in trials if r["case"] in keys], 6)
    for arm in "AB":
        keys = {q for q, first in order if first == arm}
        groups[arm + "_first"] = _summarize([r for r in trials if r["case"] in keys], 6)
    return groups


def _summarize(trials, size):
    """One record per arm per problem. A negative cost difference favors B."""
    by_key = {(r["case"], r["arm"]): r for r in trials}
    assert len(by_key) == len(trials) == 2 * size
    ids = sorted({k for k, _ in by_key})
    assert len(ids) == size
    pairs = [(by_key[q, "A"], by_key[q, "B"]) for q in ids]
    buckets = {"both": [], "A_only": [], "B_only": [], "neither": [], "unknown": []}
    for a, b in pairs:
        left, right = a["qualified"], b["qualified"]
        if left is None or right is None:
            group = "unknown"
        elif left == right:
            group = "both" if left else "neither"
        else:
            group = "A_only" if left else "B_only"
        buckets[group].append(a["case"])
    good = [(a, b) for a, b in pairs if a["case"] in buckets["both"]]
    metrics = (
        "locate",
        "first_test",
        "first_discriminating",
        "delivery",
        "receipt",
        "read",
        "self_tests",
        "other_before_delivery",
    )
    deltas = {}
    for metric in metrics:
        d = [
            b["seconds"][metric] - a["seconds"][metric]
            for a, b in good
            if a["seconds"][metric] is not None and b["seconds"][metric] is not None
        ]
        deltas[metric] = dict(pairs=len(d), median=rounded(median(d)) if d else None)
    arms = {}
    for label in ("A", "B"):
        rows = [r for r in trials if r["arm"] == label]
        available = [r for r in rows if r["seconds"]["delivery"] is not None]
        observed = [r for r in rows if r["seconds"]["observed"] is not None]
        tracked = [r for r in rows if r["tests"]["rework"] is not None]
        failed = [r for r in observed if r["qualified"] is False]
        arms[label] = dict(
            n=len(rows),
            passed=sum(r["qualified"] is True for r in rows),
            unavailable=sum(r["qualified"] is None for r in rows),
            timed=len(available),
            observed=len(observed),
            failures_timed=len(failed),
            rework_observed=len(tracked),
            observed_seconds=rounded(sum(r["seconds"]["observed"] for r in observed))
            if observed
            else None,
            delivery_seconds=rounded(sum(r["seconds"]["delivery"] for r in available))
            if available
            else None,
            failed_seconds=rounded(sum(r["seconds"]["observed"] for r in failed))
            if failed or not any(r["qualified"] is False for r in rows)
            else None,
            rework=sum(r["tests"]["rework"] for r in tracked) if tracked else None,
            rework_broad=sum(r["tests"]["rework_broad"] for r in tracked) if tracked else None,
            affected=sum(r["tests"]["rework"] > 0 for r in tracked) if tracked else None,
        )
    return dict(
        arms=arms,
        paired=buckets,
        net_pp=None
        if buckets["unknown"]
        else round(100 * (len(buckets["B_only"]) - len(buckets["A_only"])) / size, 2),
        both_passed_delta_B_minus_A=deltas,
    )


def current(r, delivery):
    return bool(
        delivery
        and delivery["production"]
        and not delivery["scope"]
        and r["kind"] == "test"
        and r["files"] == delivery["files"]
        and r["check_scope"] == delivery["check_scope"]
        and r["xml_sha"]
        and r["exit"] in (0, 1)
    )


def minimum_coverage(targets, runs, delivery):
    """Use only the last overlapping invocation. Never pool parameter subsets."""
    nodes = {}
    for target in targets:
        src = target["test"]
        path = src["path"]
        selector = path + "::" + src["symbol"]
        node = path[:-3].replace("/", ".") + "::" + src["symbol"]
        expected = set(target["expected_cases"])
        assert expected and len(expected) == len(target["expected_cases"])
        matched = [
            r
            for r in runs
            if r["kind"] == "test" and {path, selector}.intersection(r["selectors"])
        ]
        last = matched[-1] if matched else None
        states = {}
        if not last:
            status = "not_run"
        elif (
            not delivery
            or last["files"] != delivery["files"]
            or last["check_scope"] != delivery["check_scope"]
        ):
            status = "other_snapshot"
        elif (
            not current(last, delivery)
            or last["tested_files"].get(path) != src["content_sha256"]
        ):
            status = "invalid"
        else:
            states = {
                sha256(k.encode()).hexdigest(): s
                for k, s in last["outcomes"].items()
                if k.partition("[")[0] == node
            }
            if states.keys() != expected or set(states.values()) - {"passed", "failure"}:
                status = "incomplete"
            elif "failure" in states.values():
                status = "failed"
            else:
                status = "passed" if last["exit"] == 0 else "command_failed"
        counts = Counter(states.get(k) for k in expected)
        nodes[target["key"]] = dict(
            status=status,
            expected=len(expected),
            ran=counts["passed"] + counts["failure"],
            failed=counts["failure"],
            green=len(expected) if status == "passed" else 0,
        )
    assert len(nodes) == len(targets) > 0
    total = {
        key: sum(v[key] for v in nodes.values())
        for key in ("ran", "expected", "green", "failed")
    }
    return dict(
        **total,
        nodes=nodes,
        all_ran=total["ran"] == total["expected"],
        all_green=total["green"] == total["expected"],
    )


def existing_entry(choices, path, symbol):
    return symbol in choices.get(path, ())


def location(choices, loc, plans):
    initial = plans[0].get("handoff") if plans and plans[0]["reason"] == "read" else None
    entries = initial["navigation"]["entries"] if initial else []
    suitable = [existing_entry(choices, x["path"], x["symbol"]) for x in entries]
    return dict(
        recorded=bool(loc),
        matched=bool(loc and existing_entry(choices, loc["file"], loc["symbol"])),
        path_matched=bool(loc and loc["file"] in choices),
        suggested=len(entries) if initial else None,
        first_suitable=bool(suitable and suitable[0]) if initial else None,
        any_suitable=any(suitable) if initial else None,
        confirm_suggestion=any(
            v["path"] == loc["file"] and v["symbol"] == loc["symbol"] for v in entries
        )
        if initial and loc
        else None,
    )


def absent_replay(labels, delivery, *, infrastructure=False):
    """Keep the frozen denominator, including no submission and missing evidence."""
    assert "gap" in labels
    blocked = bool(infrastructure or delivery and delivery["tests"])
    return dict(
        added=bool(delivery and delivery["tests"]),
        portable=False,
        recorded=0,
        eligible=0,
        catches={k: [] for k in sorted(labels)},
        gap=None if blocked else False,
        detected=None if blocked else 0,
        total=len(labels),
        unavailable=blocked,
    )


def performed(delivery, runs, candidate):
    """A successful, last matching invocation on the delivered tree."""
    recorded = set()
    if delivery:
        for name in candidate["outcomes"]:
            node = name.partition("[")[0]
            latest = next(
                (
                    r
                    for r in reversed(runs)
                    if r["kind"] == "test" and any(selected(s, node) for s in r["selectors"])
                ),
                None,
            )
            if (
                latest
                and current(latest, delivery)
                and latest["exit"] == 0
                and latest["outcomes"].get(name) == "passed"
            ):
                recorded.add(name)
    return recorded


def detection(delivery, runs, candidate, reference, faults):
    """Keep the G11 whole-suite measure for comparison."""
    assert "gap" in faults
    recorded = performed(delivery, runs, candidate)
    good = candidate["outcomes"]
    comparable = bool(
        good
        and candidate["exit"] == reference["exit"] == 0
        and reference["outcomes"] == good
        and set(good.values()) == {"passed"}
    )
    eligible = recorded if comparable else set()
    catches = {}
    for label, result in faults.items():
        states = result["outcomes"]
        valid = (
            result["exit"] == 1
            and states.keys() == good.keys()
            and not set(states.values()) - {"failure", "passed"}
        )
        catches[label] = sorted(k for k in eligible if valid and states[k] == "failure")
    return dict(
        added=bool(delivery and delivery["tests"]),
        portable=comparable,
        recorded=len(recorded),
        eligible=len(eligible),
        catches=catches,
        gap=bool(catches["gap"]),
        detected=sum(bool(v) for v in catches.values()),
        total=len(catches),
        unavailable=False,
    )


def measures(trials):
    """Report all slots, alongside valid paired costs. Missing data never create gains."""
    by_key = {(r["case"], r["arm"]): r for r in trials}
    ids = sorted({case for case, _ in by_key})
    assert len(by_key) == len(trials) == 2 * len(ids)
    paired_rows = [(by_key[q, "A"], by_key[q, "B"]) for q in ids]
    arms = {}
    for arm in "AB":
        rows = [by_key[q, arm] for q in ids]
        minimum = [r["minimum"] for r in rows]
        green = sum(m["green"] for m in minimum)
        expected = sum(m["expected"] for m in minimum)
        ran = sum(m["ran"] for m in minimum)
        nodes = [n for m in minimum for n in m["nodes"].values()]
        risks = [r["boundaries"] for r in rows]
        navigated = [r["entry"] for r in rows if r["entry"]["suggested"] is not None]
        times = {}
        for k in (
            "locate",
            "first_test",
            "first_discriminating",
            "delivery",
            "read",
            "self_tests",
            "receipt",
            "other_before_delivery",
        ):
            measured = [r["seconds"][k] for r in rows if r["seconds"][k] is not None]
            times[k] = dict(
                count=len(measured),
                median=rounded(median(measured)) if measured else None,
                total=rounded(sum(measured)) if measured else None,
            )
        arms[arm] = dict(
            minimum=dict(
                expected=expected,
                ran=ran,
                green=green,
                failed=sum(m["failed"] for m in minimum),
                ran_pct=round(100 * ran / expected, 2),
                green_pct=round(100 * green / expected, 2),
                task_mean_green_pct=round(
                    100 * sum(m["green"] / m["expected"] for m in minimum) / len(minimum), 2
                ),
                tasks_ran=sum(m["all_ran"] for m in minimum),
                tasks_green=sum(m["all_green"] for m in minimum),
                nodes=len(nodes),
                node_status=dict(Counter(n["status"] for n in nodes)),
            ),
            boundaries=dict(
                gap_total=len(risks),
                measured=sum(not x["unavailable"] for x in risks),
                missing_tasks=sum(x["unavailable"] for x in risks),
                missing_faults=sum(x["total"] for x in risks if x["unavailable"]),
                added=sum(x["added"] for x in risks),
                portable=sum(x["portable"] for x in risks),
                verified=sum(x["eligible"] > 0 for x in risks),
                gap=sum(x["gap"] is True for x in risks),
                detected=sum(x["detected"] for x in risks if x["detected"] is not None),
                total=sum(x["total"] for x in risks),
            ),
            entry=dict(
                recorded=sum(r["entry"]["recorded"] for r in rows),
                matched=sum(r["entry"]["matched"] for r in rows),
                path_matched=sum(r["entry"]["path_matched"] for r in rows),
                navigation=len(navigated),
                first=sum(e["first_suitable"] for e in navigated),
                any=sum(e["any_suitable"] for e in navigated),
                confirmed=sum(bool(e["confirm_suggestion"]) for e in navigated),
            ),
            seconds=times,
            verification={
                k: sum(r["verification"]["repeats"][k] for r in rows)
                for k in rows[0]["verification"]["repeats"]
            },
            green_qualified=sum(
                r["qualified"] is True and r["minimum"]["all_green"] for r in rows
            ),
            tests={
                k: sum(r["tests"][k] for r in rows)
                for k in (
                    "history",
                    "history_final",
                    "history_seen",
                    "history_final_failures",
                    "tests",
                    "before",
                    "added_red_green",
                    "pytest_failures",
                    "nonzero",
                )
            },
        )
    paired = {}

    def describe(name, values):
        d = [b - a for a, b in values if a is not None and b is not None]
        paired[name] = dict(
            pairs=len(d),
            median=rounded(median(d)) if d else None,
            total=rounded(sum(d)) if d else None,
            lower=sum(z < 0 for z in d),
            equal=d.count(0),
            higher=sum(z > 0 for z in d),
        )

    for k in (
        "locate",
        "first_test",
        "first_discriminating",
        "delivery",
        "read",
        "self_tests",
        "receipt",
        "other_before_delivery",
    ):
        describe(k, [(a["seconds"][k], b["seconds"][k]) for a, b in paired_rows])
    describe(
        "matched_locate",
        [
            (a["seconds"]["locate"], b["seconds"]["locate"])
            for a, b in paired_rows
            if a["entry"]["matched"] and b["entry"]["matched"]
        ],
    )
    for topic, key in (
        ("minimum", "green"),
        ("minimum", "ran"),
        ("tests", "rework"),
        ("tests", "rework_broad"),
        ("assertions", "gap"),
        ("assertions", "detected"),
        ("boundaries", "gap"),
        ("boundaries", "detected"),
        ("entry", "matched"),
    ):
        describe(
            ("legacy_" if topic == "boundaries" else "") + key,
            [
                (a[topic][key], b[topic][key])
                for a, b in paired_rows
                if a.get(topic) is not None and b.get(topic) is not None
            ],
        )
    return dict(arms=arms, paired_delta_B_minus_A=paired)


def assertion_effect(
    delivery, runs, candidate, reference, equivalent, faults, *, unavailable=False
):
    """Per-instance positive controls plus an assertion on the single-fault overlay.

    Labels are matched by full JUnit identity. Collection errors, skipped instances,
    partial replays, mixed fixture errors and ambiguous IDs cannot provide credit.
    An unrelated failing assertion on a reference stays visible as a disagreement.
    """
    assert "gap" in faults
    requested = set(faults)
    keys = candidate["outcomes"].keys()

    def comparable(row):
        states = row["outcomes"]
        return bool(
            keys
            and keys == states.keys()
            and set(states.values()) <= {"passed", "failure"}
            and row["exit"] == int("failure" in states.values())
        )

    recorded = performed(delivery, runs, candidate)
    ok = all(comparable(x) for x in (candidate, reference, equivalent))
    positive = []
    disagreements = []
    if ok:
        for k in sorted(recorded):
            if candidate["outcomes"][k] != "passed":
                continue
            if reference["outcomes"][k] == equivalent["outcomes"][k] == "passed":
                positive.append(k)
            else:
                disagreements.append(k)
    comparable_labels = []
    catches = dict.fromkeys(sorted(requested), ())
    for label, row in faults.items():
        if ok and comparable(row):
            comparable_labels.append(label)
            caught = set(row["assertions"])
            assert all(row["outcomes"].get(k) == "failure" for k in caught)
            catches[label] = sorted(set(positive) & caught)
    return dict(
        available=not unavailable,
        recorded=len(recorded),
        comparable=ok,
        eligible=positive,
        disagreements=disagreements,
        compared=sorted(comparable_labels),
        catches={k: list(v) for k, v in catches.items()},
        gap=bool(catches["gap"]) if not unavailable else None,
        detected=sum(bool(v) for v in catches.values()) if not unavailable else None,
        total=len(requested),
    )


def assertions_summary(trials):
    """All assigned tasks and faults remain in view, including non-portable suites."""
    result = {}
    for arm in "AB":
        rows = [r["assertions"] for r in trials if r["arm"] == arm]
        result[arm] = dict(
            tasks=len(rows),
            unavailable=sum(not b["available"] for b in rows),
            recorded=sum(b["recorded"] > 0 for b in rows),
            comparable=sum(b["comparable"] for b in rows),
            eligible=sum(bool(b["eligible"]) for b in rows),
            disagreements=sum(len(b["disagreements"]) for b in rows),
            gap=sum(b["gap"] is True for b in rows),
            detected=sum(b["detected"] or 0 for b in rows),
            total=sum(b["total"] for b in rows),
            compared=sum(len(b["compared"]) for b in rows),
            at_least_one=sum(bool(b["detected"]) for b in rows),
        )
    return result


def lesson_use(plans, delivery, effect):
    """Count the available suggestion separately from a demonstrated fault detection."""
    steps = Counter()
    examples = set()
    linked = set()
    final_differences = set()
    hit_differences = set()
    for p in plans:
        for lesson in p["handoff"]["lessons"]:
            for loc in lesson.get("examples", []):
                examples.add((loc["test"]["path"], loc["line"], loc["test"]["content_sha256"]))
            for suggestion in lesson.get("assertions", []):
                stage = suggestion["step"]
                steps[stage] += 1
                locator = suggestion.get("test")
                if not locator:
                    continue
                name = (locator["path"], locator["symbol"])
                linked.add(name)
                if (
                    stage != "REVIEW_DIFFERENCE"
                    or not delivery
                    or p["request"]["scope"] != delivery["check_scope"]
                    or delivery["tests"].get(name[0]) != locator["content_sha256"]
                ):
                    continue
                node = name[0][:-3].replace("/", ".") + "::" + name[1]
                changed = set(suggestion["changed_cases"])
                final_differences.update(changed)
                for test in effect["catches"]["gap"]:
                    digest = sha256(test.encode()).hexdigest()
                    if test.split("[")[0] == node and digest in changed:
                        hit_differences.add(digest)
    return dict(
        steps=dict(steps),
        examples=len(examples),
        linked=len(linked),
        final_differences=len(final_differences),
        confirmed_gap_cases=len(hit_differences),
    )


def adoption(rows):
    reports = {}
    for side in "AB":
        group = [r["guidance"] for r in rows if r["arm"] == side]
        reports[side] = dict(
            tasks=len(group),
            steps=dict(sum((Counter(c["steps"]) for c in group), Counter())),
            **{
                field: sum(c[field] > 0 for c in group)
                for field in ["examples", "linked", "final_differences", "confirmed_gap_cases"]
            },
        )
    return reports
