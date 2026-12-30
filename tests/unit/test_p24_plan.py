from collections import Counter

import pytest

from cloud.codex.p21.core import Stop
from cloud.codex.p24 import plan


def test_diagnostic_variants_remain_nested_within_one_case():
    rows = plan.long_schedule()
    assert len(set(rows)) == len(rows) == 96
    assert Counter(s for _, _, s, _ in rows) == {"limited": 48, "whole": 48}
    assert all(
        [v for x, y, z, v in rows if (x, y, z) == (i, k, s)] == list(plan.STYLES)
        for i, k, s, _ in rows
    )
    assert set(Counter((i, k) for i, k, _, _ in rows).values()) == {6}
    assert len(set(plan.PACKAGES + plan.RESERVES)) == 9


def test_each_edit_block_contains_all_arms_in_a_balanced_order():
    rows = plan.edits()
    assert len(set(rows)) == len(rows) == 96
    for n in range(0, len(rows), 4):
        block = rows[n : n + 4]
        assert len(set((p, q) for p, q, _ in block)) == 1
        assert {a for _, _, a in block} == set(plan.ARMS)
    for place in range(4):
        assert Counter(a for _, _, a in rows[place::4]) == {k: 6 for k in plan.ARMS}


def test_offline_only_with_prior_costs_and_freeze_intact():
    offer = plan.safety()
    assert offer["status"] == "HOLD" and not offer["authorized"]
    assert not offer["paid_usd"] and not offer["provider_enabled"]
    assert not offer["history_released"] and not offer["retries"]
    assert offer["cumulative_cap_nusd"] == 10_000_000_000
    assert offer["reserve_nusd"] == 786_432_000
    assert offer["previous"]["position"] == 38 and not offer["previous"]["retry_allowed"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("evidence", "different"),
        ("previous", {}),
        ("status", "GO"),
        ("authorized", True),
        ("provider_enabled", True),
        ("reader_screen", True),
        ("computed_with_model", True),
        ("paid_usd", False),
        ("model_requests", 1),
        ("approved_positions", 8),
        ("account_queries", True),
    ],
)
def test_prior_review_cannot_expand_authority(monkeypatch, field, value):
    offer = plan.safety() | dict(
        evidence=plan.PREVIOUS, reader_screen=False, computed_with_model=False
    )
    monkeypatch.setattr(plan.review, "report", lambda mode: offer | {field: value})
    with pytest.raises(Stop):
        plan.inherited()
