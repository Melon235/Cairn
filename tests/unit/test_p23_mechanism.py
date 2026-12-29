import pytest

from cloud.codex.p21.core import Stop, digest, sha
from cloud.codex.p23 import mechanism, probes, scoring


def test_balance_and_pinned_material():
    assert len(probes.pinned()) == 16
    assert len(set(mechanism.allocation("long"))) == 24
    schedule = mechanism.allocation("adjacent")
    assert len(set(schedule)) == 16
    assert [v for _, v in schedule[::2]].count("prior") == 4


def test_no_dummy_or_excess_authority_in_control():
    subject = dict(seed={"x": "old"}, change={"x": "new"}, prior="past", texts=["now"])
    fresh = mechanism.message("adjacent", 1, "fresh", subject)
    prior = mechanism.message("adjacent", 1, "prior", subject)
    assert "change" not in fresh and "prior" not in fresh
    assert fresh["files"] == prior["files"] | prior["change"]
    assert fresh["texts"] == prior["texts"]


def test_displacement_is_measured_even_when_net_is_zero():
    delta = scoring.change([{"first": 1}, {"first": 0}], [{"first": 0}, {"first": 1}])
    assert delta == dict(lost=1, recovered=1)


def test_false_lead_does_not_count_as_an_opened_target():
    row = dict(
        candidate={"candidates": [[sha(b"y"), 1], [sha(b"x"), 1]]},
        opened=[[sha(b"y"), sha(b"other")]],
    )
    result = scoring.point(row, "candidate", "x", "y")
    assert result["wrong"] == result["opened"] == result["decoy"] == 1
    assert result["correct_open"] == result["first"] == 0
    assert result["three"] == result["five"] == 1


def test_common_top_five_window_does_not_give_credit_for_sixth():
    row = dict(guided={"candidates": [[sha(c.encode()), 1] for c in "abcdef"]})
    assert scoring.point(row, "guided", "e")["five"] == 1
    assert scoring.point(row, "guided", "f")["five"] == 0


def test_offline_receipt_for_each_current_source():
    tree = {"a.py": "def a(): pass"}
    path = sha(b"a.py")
    view = dict(candidates=[[path, 9]], size=123, view=digest([]))
    row = dict(
        input=digest("test"),
        arm="G",
        detail=1,
        messages=3,
        shown=1,
        opened=[[path, sha(tree["a.py"].encode())]],
        **dict.fromkeys(mechanism.METHODS, view),
    )
    mechanism.validate(row, tree, "test")
    with pytest.raises(Stop):
        mechanism.validate(row, {"a.py": "other"}, "test")
    with pytest.raises(Stop):
        mechanism.validate(row, tree, "different")
