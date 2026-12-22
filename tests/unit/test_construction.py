"""A deliberately incomplete change must fail at the actual application boundary."""

import pytest

from cairn.errors import CairnError
from cairn.probes import sources
from evaluation.development.flash.construction.exercise import STATES, end_to_end, tree, write


def test_package_is_the_release_boundary(tmp_path):
    for version in STATES:
        report = end_to_end(tree(version, 1), tmp_path / (version + ".pyz"), 1)
        assert report["passed"]["legacy"] == 32
        assert report["correct"] == (128 if version == "complete" else 32)
    altered = tree("complete", 1)
    altered["unexpected.py"] = b""
    with pytest.raises(ValueError):
        end_to_end(altered, tmp_path / "other.pyz", 1)


def test_scoped_file_limit(repo):
    files = tree("baseline")
    paths = sorted(name for name in files if name.startswith("app/"))
    write(repo, {name: files[name] for name in paths[:512]})
    assert len(sources(repo, ("app",))) == 512
    write(repo, {paths[512]: files[paths[512]]})
    with pytest.raises(CairnError) as caught:
        sources(repo, ("app",))
    assert caught.value.code == "SCOPE_DENIED"
    assert len(sources(repo, ("app/rates/z00",))) == 33


def test_sample_planning_uses_whole_independent_pairs():
    from evaluation.development.flash.construction.power import cutoff, power

    # Six discordant pairs all in the same direction are the first possible
    # rejection at two-sided 5%. Under the null there are two such sequences.
    assert cutoff(5) == -1 and cutoff(6) == 0
    assert power(6, 1, 0) == 2 / 64
    assert power(5, 1, 1) == 0 and power(6, 1, 1) == 1
    assert 0.83 < power(120, 0.30, 0.15) < 0.84
    with pytest.raises(ValueError):
        power(20, 0.1, 0.2)


def study_rows():
    from evaluation.development.flash.construction.study import GATES, plan

    previous = {}
    rows = []
    for i, slot in enumerate(plan(), start=1):
        key = slot["arm"], slot["feature"]
        after = f"{i:064x}"
        rows.append(
            dict(
                **slot,
                contract="a" * 64,
                before=previous.get(key, "0" * 64),
                after=after,
                gates=dict.fromkeys(GATES, True),
                minimum="pass",
                cost_nusd=20,
                elapsed_ms=1500,
            )
        )
        previous[key] = after
    return rows


def test_study_does_not_reward_local_pass_or_count_stages_as_independent():
    from evaluation.development.flash.construction.study import FEATURES, ORDERS, score

    rows = study_rows()
    assert len(rows) == 72
    for stage in (1, 2, 3, 4):
        orders = {
            "".join(r["arm"] for r in rows if r["stage"] == stage and r["feature"] == feature)
            for feature in FEATURES
        }
        assert orders == set(ORDERS)
    for row in rows:
        if row["arm"] == "G":
            row["gates"]["built"] = False
        elif row["feature"] == "quantity":
            if row["arm"] == "N" and row["stage"] == 4:
                row["gates"]["hidden"] = False
            if row["arm"] == "B" and row["stage"] == 1:
                row["gates"]["finished"] = False
    results = score(rows)
    assert results["release_comparisons"]["B-N"] == {
        "net": 1,
        "wins": ["quantity"],
        "losses": [],
        "both_pass": list(FEATURES[1:]),
        "both_fail": [],
    }
    assert results["release_comparisons"]["G-N"]["both_fail"] == ["quantity"]
    n, g, b = (results["arms"][k] for k in "NGB")
    assert n["local_pass_product_failed"] == 1 and n["released"] == 5
    assert g["nusd_per_release"] is None and g["local_pass_product_failed"] == 24
    assert b["released"] == 6 and b["all_stages"] == 5 and b["milestones"] == 23
    assert b["total_ms"] == 36000 and b["nusd_per_release"] == 80
    assert b["feature_ms"] == dict.fromkeys(FEATURES, 6000)
    assert g["ms_per_release"] is None and n["ms_per_release"] == 7200
    assert b["following_failure_nusd"] == 20 and g["following_failure_nusd"] == 18 * 20
    assert b["product_passed"] == 6 and n["product_passed"] == 5


def test_study_requires_complete_equal_lineage_and_metering():
    from evaluation.development.flash.construction.study import score

    rows = study_rows()
    with pytest.raises(ValueError):
        score(rows[:-1])
    for key, bad in [
        ("before", rows[4]["after"]),
        ("contract", "f" * 64),
        ("cost_nusd", None),
        ("gates", {}),
        ("stage", 3),
        ("stage", True),
    ]:
        changed = study_rows()
        changed[18][key] = bad
        with pytest.raises(ValueError):
            score(changed)
