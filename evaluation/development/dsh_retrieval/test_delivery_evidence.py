"""Offline audit of the release evidence, with no model or service imports."""

import json
from copy import deepcopy

import pytest
from breakdown import render
from check_results import PROJECTS, ROOT, check_timing, recompute
from judge import read_jsonl


def test_release_matches_frozen_judge_and_human_readable_rows():
    report = recompute()
    assert report == json.loads((ROOT / "results.json").read_bytes())
    assert render(report) == (ROOT / "pairs.md").read_text()


def test_byte_arithmetic_and_coverage_are_independently_recoverable():
    summary = json.loads((ROOT / "results.json").read_bytes())["overall"]
    labels = {
        r["id"]: set(r["expected"])
        for project in json.loads((ROOT / "selection.json").read_bytes())["projects"]
        for r in project["judge"]
    }
    assert len(labels) == 18
    events = [
        row
        for name in PROJECTS
        for row in read_jsonl(ROOT / "evidence" / name / "run/timing.jsonl")
        if row["phase"] == "primary"
    ]
    for mode in ("lexical", "atlas-required"):
        rows = [r for r in events if r["mode"] == mode]
        assert len(rows) == len({r["id"] for r in rows}) == 18
        hit3 = sum(len(set(r["visible"][:3]) & labels[r["id"]]) for r in rows)
        hits = sum(len(set(r["visible"]) & labels[r["id"]]) for r in rows)
        expected = summary[mode]
        assert expected["precision3"] == round(hit3 / (3 * len(rows)), 6)
        assert expected["coverage"] == round(hits / sum(map(len, labels.values())), 6)
        assert expected["prompt_bytes"]["total"] == sum(r["prompt_bytes"] for r in rows)


@pytest.mark.parametrize("fault", ["timing", "order", "scope", "size", "stability"])
def test_inconsistent_timeline_is_rejected(fault):
    labels = json.loads((ROOT / "selection.json").read_bytes())["projects"][0]["judge"]
    events = read_jsonl(ROOT / "evidence/pytest/run/timing.jsonl")
    check_timing(events, labels)
    rows = deepcopy(events)
    if fault == "timing":
        rows[1]["wall_ms"] = -1
    if fault == "order":
        rows.reverse()
    if fault == "scope":
        rows[-1]["task_hash"] = rows[0]["task_hash"]
    if fault == "size":
        rows[-1]["counters"]["query_bytes"] += 1
    if fault == "stability":
        rows[-1]["stable"] = not rows[-1]["stable"]
    with pytest.raises(AssertionError):
        check_timing(rows, labels)


def test_prior_attempt_remains_separate_and_corresponds_to_exact_displays():
    from first_attempt import reconcile

    stats = reconcile()
    assert not stats["differences"]
    assert stats == json.loads((ROOT / "interrupted/stats.json").read_bytes())


def test_postscore_positions_are_bound_to_the_same_views_and_parent_files():
    archive = ROOT / "evidence"
    positions = read_jsonl(archive / "positions.jsonl")
    controls = [
        row for name in PROJECTS for row in read_jsonl(archive / name / "controls.jsonl")
    ]
    assert len(controls) == 18
    for trace, row in zip(positions, controls, strict=True):
        assert trace["id"] == row["id"]
        assert trace["lexical_view_sha256"] == row["arms"]["lexical"]["view_sha256"]
        ref = row["arms"]["rrf_bge"]
        assert [item["path"] for item in trace["parents"]] == ref["parents"]
        for item in trace["parents"]:
            visible = ref["visible"]
            file = item["path"]
            assert item["visible_rank"] == (
                visible.index(file) + 1 if file in visible else None
            )
            assert (item["lexical_rank"] is None) == (item["blend_rank"] is None)
            assert set(item["only_shared_changes_with"]) <= set(visible) - {file}

    gaps = json.loads((archive / "import-gaps.json").read_bytes())
    meta = json.loads((archive / "meta.json").read_bytes())["projects"]
    cases = json.loads((ROOT / "results.json").read_bytes())["cases"]
    for name in PROJECTS:
        history = meta[name]["history"]
        assert (
            gaps[name]["omitted"]
            == history["eligible_sources"] - history["import_summary"]["files"]
        )
        assert set(gaps[name]["gaps"]) == {
            file
            for row in cases
            if row["project"] == name
            for file in set(row["unindexed"]) - set(row["absent"])
        }


def test_postscore_splits_account_for_all_gains_costs_and_misses():
    from audit_layers import audit

    audit_result = audit()
    sizes = audit_result["by_target_count"]
    assert [sizes[s]["lexical"]["cases"] for s in ("two", "three_to_eight")] == [12, 6]
    assert [sizes[s]["lexical"]["targets"] for s in sizes] == [24, 24]
    assert [sizes[s]["atlas-required"]["correct"] for s in sizes] == [16, 14]
    assert [sizes[s]["lexical"]["correct"] for s in sizes] == [13, 14]
    assert audit_result["missed"] == {
        "not_indexed": 6,
        "outside_rrf": 4,
        "rrf_not_parent": 4,
        "parent_not_visible": 4,
    }
    pools = audit_result["pools"]
    assert pools["parents_visible"] + pools["local_outside_parents"] == 30
    assert pools["dense_only"] == pools["dense_only_parents"] == 3
    assert pools["dense_only_visible"] == 2
    costs = audit_result["timing_and_reuse"]["atlas-required"]
    assert costs["primary"]["scored"] == costs["primary"]["parents"] == 90
    assert costs["primary"]["admitted"] == 67
    assert set(costs["reuse"].values()) == {33}
    assert audit_result["byte_delta"] == 1169

    summary = json.loads((ROOT / "results.json").read_bytes())["overall"]
    for name, change in audit_result["file_changes"].items():
        assert (
            len(change["gained"]) - len(change["lost"])
            == (summary["visible"]["effects"][name]["correct"]["net"])
        )
