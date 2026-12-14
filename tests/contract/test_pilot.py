import json

import pytest

from cairn.safety import digest
from evaluation.pilot.collect import allowed
from evaluation.pilot.replay import check_ranking, solve
from evaluation.pilot.score import ORACLE, check_trace, paired, recorded
from evaluation.pilot.workload import BY_KEY, ROOT, SPANS, TASKS


def test_trial_contract_unique_anchors_and_no_future_data():
    assert len(SPANS) == len(BY_KEY) == 44
    assert len(TASKS) == len(ORACLE) == len({task["before"] for task in TASKS}) == 28
    assert sum(not entry["rules"] for entry in ORACLE) == 2
    for n, (task, key) in enumerate(zip(TASKS, ORACLE, strict=True), 1):
        assert task["task"] == key["task"] == n
        assert not set(task).intersection({"rules", "after", "changed"})
        earlier = {f.key for f in SPANS if f.start <= n}
        assert (
            set(key["rules"])
            <= set(allowed(task, True))
            <= set(allowed(task, False))
            <= earlier
        )
        assert not any(BY_KEY[k].pending for k in allowed(task, True))
    facts = json.loads((ROOT / "facts.json").read_text())
    for span, entry in zip(SPANS, facts, strict=True):
        assert entry["source"]["code_commit"] == TASKS[span.start - 1]["before"]
        assert span.key == entry["key"]
        assert entry["kind"] == span.kind
        if span.relates:
            assert BY_KEY[span.relates].start <= span.start


def test_lifecycle_and_proposal_controls_precede_ranking():
    assert "receipt-v1" in allowed(TASKS[19], True)
    assert "receipt-v2" not in allowed(TASKS[19], False)
    assert set(allowed(TASKS[20], False)) - set(allowed(TASKS[20], True)) == {"receipt-v1"}
    assert "receipt-v2" in allowed(TASKS[20], True)
    assert "cancel-before" in allowed(TASKS[17], True)
    assert "cancel-after" not in allowed(TASKS[17], False)
    assert set(allowed(TASKS[21], False)) - set(allowed(TASKS[21], True)) == {"package-draft"}


def test_rankings_require_identical_input_and_scope():
    with pytest.raises(AssertionError):
        check_ranking(TASKS[0], {}, [{"task_digest": digest(TASKS[1])}])
    with pytest.raises(AssertionError):
        check_ranking(TASKS[0], {}, [])


def test_solver_only_extracts_visible_labels_and_filenames():
    evidence = [
        ("x", "DOMAIN_CONCEPT · guide.md", "see cache.py, cache.py and tests/x.py"),
        ("y", "ENGINEERING_CONVENTION · guide.md", "Keep the request key."),
    ]
    assert solve(evidence) == {
        "rules": ["y"],
        "files": ["cache.py", "x.py"],
        "seen": ["x", "y"],
    }
    assert solve([]) == {"rules": [], "files": [], "seen": []}


def test_pairs_describe_tasks_instead_of_treating_replays_as_independent():
    delta = paired([{"A": 1, "B": 0}, {"A": 0.5, "B": 0.5}, {"A": 0, "B": 1}], "A", "B")
    assert delta["wins"] == delta["ties"] == delta["losses"] == 1
    assert delta["mean_delta"] == 0


def test_lower_error_counts_win_without_reversing_the_reported_difference():
    results = [{"A": 2, "B": 1}, {"A": 1, "B": 0}]
    delta = paired(results, "A", "B", lower_is_better=True)
    assert delta["wins"] == 2 and delta["losses"] == 0 and delta["better"] == "lower"
    assert delta["mean_delta"] == -1 and delta["bootstrap_95"] == [-1, -1]
    assert paired(results, "A", "B")["losses"] == 2


def test_pilot_tiebreak_is_derived_only_from_pre_task_locators():
    from dataclasses import replace

    from evaluation.pilot.history import fixture_uuid

    assert len({fixture_uuid(source) for source in SPANS}) == len(SPANS)
    before = SPANS[0]
    assert fixture_uuid(before) == fixture_uuid(
        replace(before, key="unrelated", scope="different")
    )


def test_running_an_experiment_does_not_import_the_oracle_early():
    import subprocess
    import sys

    subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, evaluation.pilot.run\nassert 'evaluation.pilot.score' not in sys.modules",
        ],
        check=True,
    )


def observed_trace():
    folder = ROOT / "results"
    trace = json.loads((folder / "run.json").read_bytes())
    trace["rows"] = [
        json.loads(line) for line in (folder / "observations.jsonl").read_bytes().splitlines()
    ]
    return trace


def test_frozen_observations_reproduce_all_scores_and_task_pairs(tmp_path):
    result = recorded(ROOT / "results")
    assert result == observed_trace()
    # An edited prediction, even one that preserves all summary metrics,
    # must not pass with the previous published trace digest.
    for name in ("observations.jsonl", "run.json", "paired.csv", "summary.json"):
        (tmp_path / name).write_bytes((ROOT / "results" / name).read_bytes())
    result["rows"][0]["searches"][0]["result_sha256"] = "a" * 64
    (tmp_path / "observations.jsonl").write_text(
        "".join(
            json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n" for r in result["rows"]
        )
    )
    with pytest.raises(AssertionError, match="summary.json"):
        recorded(tmp_path)


@pytest.mark.parametrize(
    "mistake",
    ["future", "omission", "duplicate", "overflow", "task_hash", "wrong_order", "scope"],
)
def test_invalid_pilot_evidence_is_rejected_before_scoring(mistake):
    trace = observed_trace()
    first = trace["rows"][0]
    if mistake == "future":
        first["searches"][0]["labels"][0] = "receipt-v2"
    elif mistake == "omission":
        first["arms"]["A"]["seen"].pop()
    elif mistake == "duplicate":
        first["arms"]["A"]["seen"].append(first["arms"]["A"]["seen"][0])
    elif mistake == "overflow":
        first["arms"]["B"].update(error="MANDATORY_CONTEXT_OVERFLOW", complete=True)
    elif mistake == "task_hash":
        trace["tasks_digest"] = "0" * 64
    elif mistake == "wrong_order":
        trace["rows"].reverse()
    elif mistake == "scope":
        first["searches"][0]["keys"].append("package-draft")
    with pytest.raises(AssertionError):
        check_trace(trace)


@pytest.mark.parametrize(
    "field", ["receipts", "review_operations", "relations", "current_rules"]
)
def test_archive_totals_follow_the_visible_corpus(field):
    trace = observed_trace()
    trace["archive"][field] += 1
    with pytest.raises(AssertionError):
        check_trace(trace)
