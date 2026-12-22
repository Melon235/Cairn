"""Synthetic checks before sampling. No public repository or network is needed."""

import sys
from pathlib import Path

import pytest

from cairn.git import git

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sample  # noqa: E402
import score  # noqa: E402
from trace_audit import BLOCK, expected, read, stamp  # noqa: E402


def test_window_uses_paths_only_with_test_and_same_ancestral_cut(tmp_path, monkeypatch):
    repo = tmp_path / "mirror"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main", "--template=")
    source = repo / "pkg"
    checks = source / "testing"
    checks.mkdir(parents=True)
    for index in range(500):
        (source / f"entry{index}.py").write_text("raise AssertionError('do not import')\n")
    (checks / "test_shared.py").write_text("raise AssertionError('never run')\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "First")
    git(repo, "commit", "--allow-empty", "-qm", "Anchor")
    base = git(repo, "rev-parse", "HEAD").decode().strip()
    for i, n in enumerate([2, 3, 4, 5, 8, 3, 4, 5, 7, 2]):
        for index in range(i * 10, i * 10 + n):
            (source / f"entry{index}.py").write_text(f"# reserved for judge {i}\n")
        (checks / "test_shared.py").write_text(f"# check {i}\n")
        git(repo, "add", ".")
        git(
            repo,
            "commit",
            "-qm",
            f"Update the validated transport boundary for type {i} (#{i + 60})",
        )
    git(repo, "commit", "--allow-empty", "-qm", "Formatting only and internal cleanup (#999)")
    tip = git(repo, "rev-parse", "HEAD").decode().strip()
    monkeypatch.setitem(sample.PROJECTS, "local", ("local/example", "pkg", "tests"))
    monkeypatch.setattr(sample, "WINDOWS", (8, 11))
    monkeypatch.setattr(sample, "HISTORY", 1)
    assert not sample.consider(repo, "local", tip, reject=[61])["cases"]
    m = sample.consider(repo, "local", tip)
    assert m["base"] == base and len(m["attempts"]) == 2
    assert [r["stratum"] for r in m["cases"]] == list(BLOCK) * 2
    assert all(r["test_count"] == 1 and not r["absent"] for r in m["cases"])
    assert m == sample.consider(repo, "local", tip)
    dst = tmp_path / "frozen"
    sample.freeze(m, dst)
    tasks = read(dst, "queries.json")
    assert all(
        set(q) == {"id", "task", "task_hash"} and stamp(q["task"]) == q["task_hash"]
        for q in tasks
    )
    assert all("task" not in r for r in read(dst, "judge.json"))
    result = sample.cut(repo, dst, dst / "base")
    assert result["base"] == base and not git(dst / "base", "remote")
    assert b"reserved" not in (dst / "base/pkg/entry0.py").read_bytes()


def test_choice_deduplicates_titles_and_target_sets():
    rows = [
        dict(stratum=k, expected=[str(i)], pr=i, rank=str(i), task_hash=str(i))
        for i, k in enumerate(BLOCK * 2)
    ]
    assert len(sample.choose(rows)[0]) == 10
    assert not sample.choose(rows[:-1] + [dict(rows[-1], task_hash="0")])[0]
    assert not sample.choose(rows[:-1] + [dict(rows[-1], expected=["0"])])[0]


def test_block_order_balances_repeats_and_resets_each_process():
    plan = list(expected(list(range(10)), 5))
    assert len(plan) == 42 and plan[2] == (0, "lexical", "primary", 0, 0, 1)
    assert plan[12] == (0, "atlas-required", "repeat", 0, 0, 6)
    assert plan[22] == (5, "atlas-required", "primary", 0, 1, 1)
    assert plan[-1] == (9, "atlas-required", "repeat", 1, 1, 10)


def test_quality_distinct_gold_files_and_unreachable_denominator():
    q = score.quality(["x", "x", "a", "y", "b"], ["a", "b", "absent"])
    assert q == dict(returned=4, correct=2, top1=0, correct3=1, correct5=2, any=1, complete=0)
    row = {"scores": {"arm": q}, "targets": 3, "reachable": 2}
    a = score.aggregate([row], "arm")
    assert a["precision"] == 0.5 and a["recall"] == 0.666667 and a["reachable_recall"] == 1
    assert a["p3"] == 0.333333 and a["p5"] == 0.4
    assert score.quality([], ["a"])["any"] == 0


def test_gains_losses_and_signs_are_paired_without_counting_ties():
    def case(before, after):
        return {
            "project": "fixture",
            "scores": {k: score.quality(v, "abc") for k, v in [("a", before), ("b", after)]},
            "hits": {"a": set(before), "b": set(after)},
        }

    result = score.changes([case("a", "b"), case("", "ac"), case("a", "")], ("a", "b"))
    assert result["gains"] == 3 and result["losses"] == 2 and result["delta"] == 1
    assert result["better"] == result["same"] == result["worse"] == 1
    assert score.sign_test(0, 0) == 1 and score.sign_test(0, 5) == pytest.approx(1 / 16)
    rows = {
        k: dict(better=6, worse=0, delta=6, delta3=0, by_project={"A": 4, "B": 2, "C": 0})
        for k in score.EFFECTS
    }
    score.primary_tests(rows)
    assert all(
        r["observed"] and not r["supported"] and r["holm"] == 0.25 for r in rows.values()
    )
    for r in rows.values():
        r["delta3"] = -1
    score.primary_tests(rows)
    assert not any(r["observed"] for r in rows.values())


def test_one_right_entry_can_be_lost_and_replaced_by_another():
    arms = {}
    for name in score.ARMS:
        parents = [] if name in ("lexical", "before_reserve_local") else ["b", "a"]
        shown = ["x", "a"] if not parents else ["b", "x"]
        arms[name] = dict(
            visible=shown,
            parents=parents,
            offered=["x", "a", "b"],
            shared=[],
            binding=[],
            locator=[],
            bytes=42,
            bridges=[],
            flow=[
                dict(
                    signal="POSITIVE",
                    state="VISIBLE" if p in shown else "PACK_LIMIT",
                    lexical=True,
                )
                for p in parents
            ],
        )
    row = score.case_scores(
        "toy",
        dict(id="one", pr=135, stratum="3-4", expected=["a", "b", "z"], absent=["z"]),
        dict(
            arms=arms,
            pools={"bm25": ["a"], "rrf": ["b", "a"], "dense": ["b"]},
            branch_ms={},
            warm=True,
        ),
        {"a", "b", "x"},
    )
    delta = score.changes([row], score.EFFECTS["full_vs_local"])
    assert delta["gains"] == delta["losses"] == 1 and delta["same"] == 1
    assert row["reachable"] == 2 and row["flow"]["correct_PACK_LIMIT"] == 1
    assert row["scores"]["rrf_bge_offered"]["correct"] == 2


def test_trace_mismatch_is_rejected_before_scoring():
    from trace_audit import validate_control

    ctrl = {
        "arms": {
            k: dict(
                visible=[],
                parents=[],
                offered=[],
                shared=[],
                locator=[],
                binding=[],
                flow=[],
                bytes=200,
                bridges=[],
            )
            for k in score.ARMS
        },
        "pools": {"dense": ["x"], "bm25": [], "rrf": ["x"]},
        "branch_ms": {"bm25_ms": 1.0, "vector_ms": 1.0, "embed_ms": 0.5, "bge_ms": 2.0},
    }
    validate_control(ctrl, {"x"})
    ctrl["arms"]["lexical"]["visible"] = ["x"]
    with pytest.raises(AssertionError):
        validate_control(ctrl, {"x"})
    ctrl["arms"]["lexical"]["offered"] = ["x"]
    ctrl["arms"]["lexical"]["bytes"] = 3801
    with pytest.raises(AssertionError):
        validate_control(ctrl, {"x"})
