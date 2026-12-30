"""A revision has to keep the same bars, including the untuned comparison."""

from copy import deepcopy

import pytest

from cloud.codex.p21.core import Stop
from cloud.codex.p24 import plan
from cloud.codex.p24.follow import design, grade, run


def sample():
    measure = dict(n=48, first=10, five=20, wrong=37)
    views = {p: dict(measure) for p in plan.READERS}
    scopes = {s: dict(total=dict(readers=deepcopy(views))) for s in plan.SCOPES}
    return scopes, dict(swapped=0, unstable=0, stop_open=0, distracted=0)


def test_separate_repair_and_replacement_roster():
    assert design.intent() == "c06166b0962418058871079be425add31a0256a364098ac1b78c17f2a6b42aed"
    assert design.cohort(()) == design.CANDIDATES
    assert design.cohort([("pluggy", "SOURCE")])[1] == design.ALTERNATES[0]
    for changes in [
        [("pluggy", "LOW_SCORE")],
        [("marshmallow", "SOURCE")],
        [("natsort", "BEHAVIOR")] * 2,
        [("toml", "SOURCE")] * 5,
    ]:
        with pytest.raises(Stop):
            design.cohort(changes)


@pytest.mark.parametrize("scope", plan.SCOPES)
@pytest.mark.parametrize("name", plan.READERS[:-1])
@pytest.mark.parametrize("field,change", [("first", 1), ("five", 1), ("wrong", -1)])
def test_no_replacing_a_failed_reference_with_easier_comparison(scope, name, field, change):
    scores, risks = sample()
    assert design.criteria(scores, risks, True)["retained"]
    scores[scope]["total"]["readers"][name][field] += change
    assert design.criteria(scores, risks, True) == dict(
        ranking=False, handover=True, stress=True, retained=False
    )


def test_missing_history_stress_or_controls_blocks_retention():
    scores, risks = sample()
    assert not design.criteria(scores, risks, False)["retained"]
    for k in risks:
        row = risks | {k: 1}
        assert not design.criteria(scores, row, True)["retained"]
        for invalid in (-1, False, "0"):
            with pytest.raises(Stop):
                design.criteria(scores, risks | {k: invalid}, True)
    scores["limited"]["total"]["readers"]["guided"]["n"] = 47
    with pytest.raises(Stop):
        design.criteria(scores, risks, True)


def test_three_variations_are_one_problem_per_scope():
    rows = [
        dict(
            project=str(p),
            case=i,
            scope=s,
            style=v,
            initial=dict(rank=1 if i <= 2 else 0, files=2, decoy=0, size=180),
            guided=dict(rank=0),
            candidate=dict(rank=1 if i > 1 else 0),
        )
        for p, i, s, v in plan.long_schedule()
    ]
    result = grade.comparison(rows)
    for cell in result.values():
        assert cell["groups"] == dict(wins=8, losses=4, ties=4)
        assert cell["first"] == dict(gains=24, losses=12, both=12, neither=0)
        assert cell["initial"]["n"] == 48
    with pytest.raises(Stop):
        grade.comparison(rows[:-1])


def test_primary_controls_must_be_identical_on_non_report(monkeypatch):
    # Isolate the cross-version invariant from display validation covered separately.
    monkeypatch.setattr(run.mechanism, "validate", lambda *args, **kwargs: None)
    row = dict(
        prior_route="ABSENT",
        route="ABSENT",
        candidate={"candidates": []},
        initial={"candidates": []},
    )
    run.check(row, {}, "", False)
    for edit in (dict(route="REPORT"), dict(initial={"candidates": [[1, 2]]})):
        with pytest.raises(Stop):
            run.check(row | edit, {}, "", False)


def test_extra_candidate_file_cannot_silently_enter_installation(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "ROOT", tmp_path)
    sources = tmp_path / "src/cairn_reports"
    sources.mkdir(parents=True)
    for filename in run.SOURCES:
        (sources / filename).write_text("# test\n")
    assert run.source()
    (sources / "unregistered.py").write_text("# test\n")
    with pytest.raises(Stop):
        run.source()


@pytest.mark.parametrize("item", ["READER", "LAB", "GRADER"])
def test_pins_before_any_new_input(item, monkeypatch):
    from cloud.codex.p24.follow import lock

    lock.verify()
    monkeypatch.setattr(lock, item, "0" * 64)
    with pytest.raises(Stop):
        lock.verify()
