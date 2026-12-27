"""No provider or approvals. Arithmetic, report reconstruction and HOLD are offline."""

import dataclasses
import json
import socket
import sys
from fractions import Fraction

import pytest

from cloud.codex.p20.p21 import admission, costs, design


def test_one_paired_line_per_arm_per_stage():
    rows = list(design.plan())
    assert design.verify(rows) == 72
    for step in (1, 2, 3, 4):
        for rank in (1, 2, 3):
            for arm in ("N", "B", "G"):
                assert sum((r.step, r.rank, r.arm) == (step, rank, arm) for r in rows) == 2
    for invalid in [
        rows[:-1],
        rows + [rows[-1]],
        rows[::-1],
        [rows[1], rows[0], *rows[2:]],
        [dataclasses.replace(rows[0], line=True), *rows[1:]],
        [*rows[3:6], *rows[:3], *rows[6:]],
        [dataclasses.replace(rows[0], arm="other"), *rows[1:]],
    ]:
        with pytest.raises(ValueError):
            design.verify(invalid)


def outcomes(count):
    return {i: i <= count for i in design.LINES}


@pytest.mark.parametrize(
    "b,n,p",
    [
        (0, 0, Fraction(1)),
        (6, 0, Fraction(1, 32)),
        (4, 0, Fraction(1, 8)),
        (3, 2, Fraction(1)),
        (1, 5, Fraction(7, 32)),
    ],
)
def test_exact_mcnemar(b, n, p):
    assert design.exact(b, n) == design.exact(n, b) == p


@pytest.mark.parametrize("counts", [(72, 0), (True, 1), (-1, 5), (5, 2)])
def test_independent_denominator(counts):
    with pytest.raises(ValueError):
        design.exact(*counts)


def test_incomplete_or_unsigned_not_negative():
    for wrong in [
        {1: False},
        {**outcomes(3), 7: False},
        {**outcomes(3), 4: None},
        {**outcomes(3), 5: 1},
        {**outcomes(3), 2: "failed"},
    ]:
        with pytest.raises(ValueError):
            design.paired(wrong, outcomes(4))


def test_expansion_requires_all_six_conditions():
    args = dict(
        b=outcomes(4),
        n=outcomes(2),
        model_nusd=(25, 10),
        target_ms=(500, 200),
        baseline_ok=True,
        protected=True,
    )
    result = design.expansion(**args)
    assert result["consider_further_study"] and all(result["criteria"].values())
    assert result["pairs"] == dict(
        both=2, other_only=2, baseline_only=0, neither=2, difference=2, p="1/2"
    )
    for updates in [
        dict(n=outcomes(0)),
        dict(b=outcomes(3)),
        dict(n=outcomes(3)),
        dict(baseline_ok=False),
        dict(protected=False),
        dict(model_nusd=(26, 10)),
        dict(model_nusd=(10, None)),
        dict(target_ms=(501, 200)),
        dict(target_ms=(300, 0)),
        dict(target_ms=(None, 200)),
        dict(model_nusd=(0, 10)),
        dict(target_ms=(0, 200)),
    ]:
        assert not design.expansion(**(args | updates))["consider_further_study"]
    assert design.per_success(25, 10, 4, 2) == Fraction(5, 4)
    assert design.per_success(1, 1, 1, 0) is None


@pytest.mark.parametrize(
    "usage",
    [
        (0, 0),
        (True, 1, 0),
        (1, -2, 3),
        (0.5, 1, 0),
        (1, "0", 0),
    ],
)
def test_pricing_rejects_missing_or_coerced_numbers(usage):
    with pytest.raises(ValueError):
        costs.total(usage)


def test_peak_and_cache_scenarios():
    data = costs.report()
    assert data["known_at_peak"] == "0.209913648"
    assert data["last_dispatch_peak_not_balance"] == "0.995736444"
    assert data["reserve"] == "0.786432000"
    assert data["authorized"] is data["current_history_confirmed"] is False
    mixed = data["examples"]["observed_mix"]
    assert mixed[0]["calibration"] == "0.033053138"
    assert mixed[0]["formal"] == "0.396637648"
    assert mixed[0]["combined"] == "0.429690785"
    assert mixed[6]["with_losses"] == "5.148282785"
    cold = data["examples"]["no_cache"]
    assert cold[0]["formal"] == "2.121932628"
    assert cold[6]["fits_example_only"]
    heavy = data["examples"]["twice_cold"]
    assert heavy[6]["scenario_plus_next"] == "11.098281136"
    assert not heavy[6]["fits_example_only"]
    assert not data["examples"]["fivefold_cold"][0]["fits_example_only"]
    with pytest.raises(ValueError):
        costs.EXAMPLES[0].summary(7)


def test_any_unknown_exposure_stops_new_credit():
    risk = costs.PEAK_OBSERVED
    cap = costs.LIMIT
    free = cap - risk - costs.RESERVE
    assert costs.fits(risk, free - 1, 1, cap)
    assert not costs.fits(risk, free, 1, cap)
    assert not costs.fits(risk, free - 1, 1, cap - 1)
    assert not costs.fits(risk, free - 1, 1, cap + 1)
    assert not costs.fits(costs.KNOWN - 1, 0, 0, cap)
    assert not costs.fits(costs.KNOWN, 0, 0, cap)
    assert not costs.fits(costs.PEAK_OBSERVED - 1, 0, 0, cap)
    for n in (None, -1, False, 0.0, "0"):
        for i in range(4):
            values = [risk, free, 0, cap]
            values[i] = n
            assert not costs.fits(*values)


def test_public_review_cannot_spend(monkeypatch, capsys):
    def offline(*a, **kw):
        raise AssertionError("Unexpected I/O")

    monkeypatch.setattr(socket, "socket", offline)
    monkeypatch.setattr(socket, "getaddrinfo", offline)
    monkeypatch.setattr(sys, "argv", ["offline"])
    assert admission.main() == 2
    data = json.loads(capsys.readouterr().out)
    assert data["external_requests"] == data["account_queries"] == 0
    assert data["status"] == "HOLD" and not data["authorized"] and not data["retry_allowed"]
    assert data["pending_position"] == 38 and data["previous_claim"] == "START_CONSUMED"
    assert not data["live_history_verified"]
    assert data["blind"]["unresolved"] == [21]
    assert not data["recovery"]["separate_infrastructure"]
    assert len(data["remaining"]) == 8


@pytest.mark.parametrize(
    "reason", ["input", "reader", "approval", "claim", "registration", "missing"]
)
def test_zero_launch_paths_even_on_modified_input(monkeypatch, capsys, reason):
    monkeypatch.setattr(sys, "argv", ["offline"])
    if reason == "input":
        monkeypatch.setattr(admission, "PUBLIC", "0" * 64)
    elif reason == "reader":
        monkeypatch.setattr(admission, "READER", "f" * 64)
    elif reason == "approval":
        monkeypatch.setattr(sys, "argv", ["offline", "--approve"])
    elif reason == "claim":
        monkeypatch.setattr(admission, "PARENT", "0" * 40)
    elif reason == "registration":
        monkeypatch.setattr(admission, "REGISTER", "0" * 64)
    else:
        monkeypatch.setattr(admission, "DOCUMENTS", ["not_a_real_record"])
    assert admission.main() == 1
    assert json.loads(capsys.readouterr().out) == {"status": "INVALID", "authorized": False}


def test_all_four_thousand_ninety_six_final_outcomes():
    from itertools import product

    for x in product((True, False), repeat=6):
        for y in product((True, False), repeat=6):
            lhs, rhs = (dict(zip(design.LINES, values, strict=True)) for values in (x, y))
            a, b = design.paired(lhs, rhs), design.paired(rhs, lhs)
            assert a["p"] == b["p"] and 0 < Fraction(a["p"]) <= 1
            assert a["difference"] == -b["difference"] == sum(x) - sum(y)
            assert sum(a[k] for k in ("other_only", "baseline_only", "both", "neither")) == 6


def test_partial_reports_distinguish_unobserved_from_declared_failures():
    b = {1: True, 2: True, 3: False, 4: "unconfirmed", 5: "not_run", 6: "not_run"}
    n = {1: False, 2: "unconfirmed", 3: True, 4: True, 5: "not_run", 6: "not_run"}
    assert design.bounds(b, n) == dict(
        other=dict(passed=2, failed=1, unconfirmed=1, not_run=2),
        baseline=dict(passed=2, failed=1, unconfirmed=1, not_run=2),
        complete_pairs=2,
        minimum_difference=-3,
        maximum_difference=3,
    )
    with pytest.raises(ValueError):
        design.paired(b, n)
    for v in (0, 1, "", None, {"pending": True}, ["unconfirmed"]):
        with pytest.raises(ValueError):
            design.bounds({**b, 4: v}, n)


def test_every_missing_pair_interval_is_attainable():
    from itertools import product

    for a, b in product((True, False, "unconfirmed", "not_run"), repeat=2):
        left, right = {**outcomes(2), 5: a}, {**outcomes(1), 5: b}
        limits = design.bounds(left, right)
        scores = []
        for x, y in product((True, False), repeat=2):
            if (type(a) is bool and x != a) or (type(b) is bool and y != b):
                continue
            scores.append(design.paired({**left, 5: x}, {**right, 5: y})["difference"])
        assert (min(scores), max(scores)) == (
            limits["minimum_difference"],
            limits["maximum_difference"],
        )


def test_round_projection_uses_both_public_complete_rounds_and_one_late_case(monkeypatch):
    assert costs.phases() == dict(repeat_second="0.440408520", repeat_single="0.601844040")
    monkeypatch.setattr(costs, "ROUNDS", costs.ROUNDS[:2])
    with pytest.raises(ValueError):
        costs.report()


@pytest.mark.parametrize(
    "part,key,value",
    [
        (None, "physical_hosts", 2),
        (None, "physical_hosts", True),
        (None, "external_signer", True),
        (None, "program", "0" * 64),
        ("memory", "workspace_blocks", 3),
        ("memory", "identical_builds", 2),
        ("memory", "image", "changed"),
        ("memory", "fresh_indices", False),
        ("schedule", "arrivals", 77),
        ("cuts", "duplicates", 1),
        ("cuts", "frames", 99),
        ("headroom", "reconstructed", 32),
        ("synthetic", "denied", 7),
        ("memory", "installed_entries", 1462),
        ("synthetic", "boots", 3),
        ("schedule", "duplicates", False),
    ],
)
def test_local_review_requires_every_observation(monkeypatch, part, key, value):
    expected = admission.read(admission.HERE.parent / "rehearsal.json")
    real_program = expected["program"]
    target = (
        expected
        if part is None
        else expected[part]
        if part == "memory"
        else expected["cases"][part]
    )
    target[key] = value
    monkeypatch.setattr(admission, "read", lambda path: expected)
    monkeypatch.setattr(admission.lab, "identity", lambda: real_program)
    with pytest.raises(ValueError):
        admission.recovery()


def test_public_metering_matches_the_settlement_and_the_proposal():
    from decimal import Decimal

    folder = admission.HERE.parents[1]

    def table(path):
        return {
            parts[0]: parts[1:]
            for row in path.read_text(encoding="utf-8").splitlines()
            if row.startswith("| ")
            for parts in [[item.strip() for item in row.split("|")[1:-1]]]
        }

    old = table(folder / "Cloud-04.md")
    for key, expected in zip(
        ("第一轮", "第二轮", "第三轮位置 37", "已结算小计", "位置 38 开放租约"),
        [*costs.ROUNDS, (37, 440, *costs.CLOSED), (0, 10, *costs.OPEN)],
        strict=True,
    ):
        *values, total = old[key]
        assert tuple(int(v.replace(",", "")) for v in values) == expected
        assert Decimal(total) * costs.USD == costs.total(expected[2:])
    proposal = table(folder / "P2.1-validation.md")
    summary = costs.report()["examples"]
    for row, name in zip(
        (
            "已结算平均，沿用原缓存比例",
            "同量，全部输入按未命中",
            "双倍用量，无缓存",
            "五倍用量，无缓存",
        ),
        ("observed_mix", "no_cache", "twice_cold", "fivefold_cold"),
        strict=True,
    ):
        values = summary[name]
        cells = [values[0][k] for k in ("calibration", "formal", "combined")]
        assert proposal[row] == [
            f"${Decimal(amount):.6f}" for amount in [*cells, values[6]["with_losses"]]
        ]


def test_closed_round_must_use_the_registered_group(monkeypatch):
    entries = list(costs.ledger.SCHEDULE)
    entries[36] = {**entries[36], "arm": "N"}
    monkeypatch.setattr(costs.ledger, "SCHEDULE", entries)
    with pytest.raises(ValueError):
        costs.report()
