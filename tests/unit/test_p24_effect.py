"""Paired three-way baselines and negative controls for the installed score."""

from copy import deepcopy

import pytest

from cloud.codex.p20.p21 import costs
from cloud.codex.p21.core import Stop, digest
from cloud.codex.p24 import effect, plan


def cell(p, k, reader, *, link=True, wrong=False):
    linked = k != "first" and reader in ("candidate", "previous")
    memory = reader != "current"
    target = None if k in ("withdrawal", "ambiguous") else "a"
    base = target if k != "continue" else None
    lead = target if memory and (base or (linked and link)) else None
    if wrong:
        lead = "b"
    selected = base or lead
    metrics = effect.indicators(
        target=target,
        linked=linked,
        baseline=base,
        shown=lead,
        opened=lead,
        selected=selected,
        accepted=selected == target,
    )
    messages = 1 if k == "withdrawal" else 3 + 2 * bool(lead) + 5 * bool(selected)
    return dict(
        project=p,
        kind=k,
        reader=reader,
        **metrics,
        delivery=digest([p, selected]),
        judgment=digest([p, selected, target]),
        reason="withdrawn"
        if k == "withdrawal"
        else "resume"
        if metrics["changed"]
        else ("path" if base else "unresolved"),
        route="OFF" if not memory else ("REPORT" if lead else "ABSENT"),
        context=120 if memory else 0,
        failures=int(selected != target) * (int(bool(target)) + int(bool(selected))),
        changes=2 * int(bool(selected)),
        messages=messages,
        input_bytes=1000 * messages,
        reply_bytes=100 * messages,
        provider_requests=0,
        actual_nusd=0,
        shadow_nusd=costs.total((1000 * messages, 0, 100 * messages)),
    )


def test_coincidence_and_causal_difference_are_separate():
    rows = [cell(*t) for t in plan.edits()]
    summary = effect.summarize(rows)
    assert summary["screen"] is True
    study = summary["total"]
    assert study["arms"]["candidate"]["matched"] == 16
    assert study["arms"]["candidate"]["effect"] == 4
    assert study["arms"]["current"]["miss"] == 4
    assert study["arms"]["current"]["safe"] == 8
    assert study["vs"]["previous"] == dict(both=24, neither=0, gains=0, losses=0, different=0)
    for name in ("unlinked", "current"):
        assert study["vs"][name] == dict(both=20, neither=0, gains=4, losses=0, different=4)
        assert all(v["vs"][name]["gains"] == 3 for v in summary["without"].values())
    assert summary["checks_per_round"] == 1728
    assert not effect.summarize([cell(*t, link=False) for t in plan.edits()])["screen"]


def test_report_instead_of_hiding_a_harmful_choice():
    rows = [cell(*t, wrong=t == (1, "continue", "candidate")) for t in plan.edits()]
    summary = effect.summarize(rows)
    assert summary["screen"] is False
    assert summary["total"]["arms"]["candidate"]["harm"] == 1
    assert summary["total"]["vs"]["previous"]["losses"] == 1


@pytest.mark.parametrize(
    "key,wrong",
    [
        ("accepted", True),
        ("provider_requests", 1),
        ("actual_nusd", 1),
        ("shadow_nusd", 1),
        ("context", 3673),
        ("reason", "report"),
        ("linked", True),
        ("opened", True),
        ("relevant", True),
        ("required", 1),
        ("effect", True),
        ("failures", 0),
        ("delivery", digest("other")),
        ("judgment", digest("other")),
        ("raw_text", "never"),
    ],
)
def test_hand_edited_metrics_are_rejected(key, wrong):
    rows = [cell(*t) for t in plan.edits()]
    first = rows[0]
    assert first["reader"] == "current"
    copy = deepcopy(rows)
    copy[0][key] = wrong
    with pytest.raises(Stop):
        effect.summarize(copy)


def test_balanced_groups_not_replaceable_or_reorderable():
    rows = [cell(*t) for t in plan.edits()]
    for invalid in (rows[1:], rows * 2, list(reversed(rows)), [rows[1]] + rows[1:]):
        with pytest.raises(Stop):
            effect.summarize(invalid)
