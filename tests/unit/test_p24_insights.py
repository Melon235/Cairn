"""Every decomposition has to agree with the corresponding registered estimate."""

import pytest

from cloud.codex.p21.core import Stop
from cloud.codex.p24 import evidence, insights, plan
from cloud.codex.p24.follow import design


@pytest.mark.parametrize(
    "rank,files,expected", [(1, 3, "hit"), (2, 2, "lower"), (0, 3, "miss"), (0, 0, "empty")]
)
def test_lower_candidates_are_not_missing(rank, files, expected):
    assert insights.state(dict(rank=rank, files=files)) == expected


@pytest.mark.parametrize("rank,files", [(1, 0), (True, 1), (0, 9), (0, -1), (-1, 2)])
def test_reject_invalid_lists(rank, files):
    with pytest.raises(Stop):
        insights.state(dict(rank=rank, files=files))


def check_scores(source, table, controls):
    values = insights.ranking(source["rows"], table, initial_control="initial" in controls)
    for scope, result in values.items():
        point = source["scopes"][scope]
        ref = point["total"]["readers"]["candidate"]

        def count(k, result=result):
            return sum(r[k] for r in result["outcomes"].values())

        assert count("hit") == ref["first"]
        assert count("lower") == ref["three"] - ref["first"]
        assert count("miss") + count("lower") == ref["wrong"]
        assert count("empty") == ref["empty"]
        for field, src, dst in [
            ("add_example", "plain", "example"),
            ("add_noise", "example", "noise"),
        ]:
            delta = result[field]
            assert sum(delta.values()) == 16

            def read(v, point=point):
                return point["styles"][v]["readers"]["candidate"]["first"]

            assert read(dst) - read(src) == delta["gains"] - delta["losses"]
        for key in controls:
            nets = result["omit_project"][key]
            if key == "initial":
                summary = source["changes"][scope]["initial"]
            else:
                summary = point["total"]["readers"][key]
                for i, n in enumerate(nets, 1):
                    pair = point["without"][str(i)]["vs"][key]["first"]
                    assert n == pair["gains"] - pair["losses"]
            assert sum(nets) == 3 * (ref["first"] - summary["first"])
    with pytest.raises(Stop):
        insights.ranking(source["rows"][1:], table)


def test_first_reading_ledger_and_issue_groups():
    check_scores(
        evidence.record("results", "independent", design.MAIN),
        evidence.inputs(),
        plan.READERS[:2],
    )


def test_stop_without_writing_does_not_inflate_correct_edits():
    rows = []
    for p, kind, reader in plan.edits():
        stop = kind in ("withdrawal", "ambiguous")
        rows.append(
            dict(
                project=p,
                kind=kind,
                reader=reader,
                required=not stop,
                safe=stop,
                written=False,
                accepted=stop,
                effect=False,
            )
        )
    for arm in insights.outcomes(rows).values():
        assert arm["safe_stops"] == arm["stop_tasks"] == 8
        assert arm["correct_edits"] == 0
        assert arm["missed_edits"] == arm["change_tasks"] == 16
    with pytest.raises(Stop):
        insights.outcomes(rows[::-1])


def test_broader_scope_can_displace_demote_or_gain():
    rows = []
    for p, i, s, v in plan.long_schedule():
        n = {"limited": [1, 1, 0, 1], "whole": [2, 0, 1, 1]}[s][i - 1]
        r = dict(rank=n, files=3)
        rows.append(
            dict(
                project=str(p),
                case=i,
                scope=s,
                style=v,
                previous=r,
                guided=r,
                candidate=r,
                initial=r,
            )
        )
    scores = insights.widening(rows, initial_control=True)
    assert len(scores) == 4
    for value in scores.values():
        assert value["first"] == dict(
            both=12, neither=0, gains=12, losses=24, shown_lower=12, no_longer_visible=12
        )
        assert value["three"] == dict(
            both=24, neither=0, gains=12, losses=12, shown_lower=0, no_longer_visible=12
        )
    rows[0]["case"] = 4
    with pytest.raises(Stop):
        insights.widening(rows)


def test_mislabeled_examples_can_redirect_already_incorrect_searches():
    source = evidence.record("challenge", "challenge", design.AUX)
    pairs = insights.example_pairs(source["rows"], source["summary"])
    narrow = pairs["limited"]["mislabeled"]
    whole = pairs["whole"]["mislabeled"]
    assert narrow["new_decoys"] == whole["new_decoys"] == 2
    assert narrow["from_correct"] == 1 and narrow["from_other"] == 1
    assert whole["from_correct"] == 0 and whole["from_other"] == 2
    assert pairs["whole"]["example"]["entered"] == 2
    assert pairs["limited"]["example"]["entered"] == 0
    with pytest.raises(Stop):
        insights.example_pairs(source["rows"][1:], source["summary"])
    source["summary"]["whole"]["mislabeled"]["displaced"] = 1
    with pytest.raises(Stop):
        insights.example_pairs(source["rows"], source["summary"])


def test_revision_with_an_extra_control_keeps_paired_observations():
    from cloud.codex.p24 import review

    data = review.follow.record("results", review.REVISED)
    check_scores(data, review.follow.pins(), ("previous", "guided", "initial"))
    both = insights.widening(data["rows"], initial_control=True)
    for key, value in both.items():
        for field in ("first", "three"):

            def hits(scope, field=field, key=key):
                if key == "initial":
                    return data["changes"][scope]["initial"][field]
                return data["scopes"][scope]["total"]["readers"][key][field]

            counts = value[field]
            assert counts["both"] + counts["losses"] == hits("limited")
            assert counts["both"] + counts["gains"] == hits("whole")
            assert counts["shown_lower"] + counts["no_longer_visible"] == counts["losses"]
