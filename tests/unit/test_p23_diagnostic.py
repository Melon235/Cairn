import pytest

from cloud.codex.p21.core import Stop, load
from cloud.codex.p23 import common, diagnostic


def evidence():
    return load(common.HERE / "mechanism.json")


def test_summary_screens_without_opening_hidden_answers():
    data = evidence()
    assert diagnostic.validate(data) is data["screen"]
    assert data["counts"]["clients"] == 40
    assert data["default_changed"] is False


@pytest.mark.parametrize(
    ("path", "wrong"),
    [
        ("counts/rejections", 95),
        ("counts/provider", 1),
        ("counts/account", False),
        ("counts/loopback", 0),
        ("counts/signed_origins", 7),
        ("adjacent/pairs/correct/both", 9),
        ("adjacent/metrics/fresh/guided/exact/opened", 1),
        ("long/metrics/scope/candidate/plain/first", True),
        ("long/metrics/whole/guided/example_change/lost", False),
        ("long/metrics/whole/candidate/total/first", 13),
        ("default_changed", True),
        ("code", "0" * 64),
    ],
)
def test_summary_cannot_claim_unobserved_contacts_or_change_counts(path, wrong):
    data = evidence()
    target = data
    *parents, key = path.split("/")
    for p in parents:
        target = target[p]
    target[key] = wrong
    with pytest.raises(Stop):
        diagnostic.validate(data)


def test_root_and_derived_decisions_are_bound():
    for field in ("screen", "roots", "no_increase", "long"):
        data = evidence()
        if field == "screen":
            data[field] = not data[field]
        elif field == "roots":
            data[field]["adjacent"] = data[field]["long"]
        else:
            values = (
                data[field] if field == "no_increase" else data[field]["comparisons"]["scope"]
            )
            values["strict"] = not values["strict"]
        with pytest.raises(Stop):
            diagnostic.validate(data)


def test_nonexistent_symbol_has_no_valid_hit_even_if_row_is_consistent():
    data = evidence()["adjacent"]
    row = data["metrics"]["prior"]["report"]["missing"]
    row.update(first=1, three=1, five=1, empty=7, wrong=0, decoy=0)
    with pytest.raises(Stop, match="NO_TARGET"):
        diagnostic.transitions(data)


def test_candidate_first_hit_requires_the_corresponding_real_open():
    row = dict(
        n=4, first=2, three=3, five=3, wrong=1, empty=1, opened=3, correct_open=2, decoy=1
    )
    diagnostic.point(row, 4, True)
    for replacement in (
        {"opened": 2},
        {"correct_open": 3},
        {"five": 4},
        {"three": 1},
        {"decoy": 2},
    ):
        with pytest.raises(Stop):
            diagnostic.point(row | replacement, 4, True)


def test_rank_loss_is_split_into_missing_and_lower_but_still_present():
    from cloud.codex.p23 import overlap

    top = dict(first=1, three=1, five=1)
    lower = top | dict(first=0)
    absent = dict(first=0, three=0, five=0)
    result = overlap.compare([lower, absent, top, top], [top, top, absent, top])
    assert result == dict(
        first_baseline=2,
        first_candidate=1,
        first_both=1,
        five_baseline=1,
        five_both=2,
        five_candidate=1,
        displaced=1,
        absent=1,
        lost_in_top_three=1,
    )
