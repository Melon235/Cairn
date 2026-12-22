"""Pre-registered paired endpoints. All timestamps are nanoseconds except fields named seconds."""

from collections import Counter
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
    if not record["production"] or record["seconds"] > 1200 or record["scope"] or violations:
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
            sum(a["seconds"] for a in actions if a["name"] in {"submit", "receipt"})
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
    assert len(fresh) == 8
    groups = {"no_full_older_match": _summarize([r for r in trials if r["case"] in fresh], 8)}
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
