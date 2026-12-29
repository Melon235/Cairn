import pytest

from cloud.codex.p20.p21 import costs
from cloud.codex.p21 import calibration
from cloud.codex.p21.core import Stop
from cloud.codex.p23 import admission, counter, plan, review


def old():
    return dict(
        evidence=plan.PRIOR,
        previous=dict(
            live_history_verified=False,
            original_pending=38,
            retry=False,
            start="START_CONSUMED",
        ),
        status="HOLD",
        authorized=False,
        now_reconciled=False,
        model_requests=0,
        account_queries=0,
        paid_usd=0,
        outstanding=list(admission.REQUIRES),
        formal=list(admission.FORMAL),
    )


@pytest.mark.parametrize("reader_ok", [True, False])
def test_retrieval_screen_cannot_authorize_any_contact(reader_ok):
    result = admission.hold(old(), reader_ok)
    assert result["status"] == "HOLD"
    assert result["authorized"] is result["provider_enabled"] is False
    assert not result["approved_positions"] and not result["account_queries"]
    assert result["previous"]["position"] == 38 and not result["previous"]["retry_allowed"]
    assert result["previous"]["recovery"] == "NO_SIGNED_DELIVERY"
    assert ("OFFLINE_RETRIEVAL_SCREEN_FAILED" in result["requirements"]) == (not reader_ok)


@pytest.mark.parametrize(
    "change",
    [
        {"authorized": True},
        {"status": "GO"},
        {"formal": []},
        {"now_reconciled": True},
        {"evidence": "f" * 64},
        {"model_requests": 1},
        {"paid_usd": False},
        {"account_queries": 1},
        {"outstanding": []},
        {"previous": dict(original_pending=37)},
    ],
)
def test_no_implicit_transfer_of_historical_authority(change):
    with pytest.raises(Stop):
        admission.hold(old() | change, True)


def test_exact_caps_never_round_up_or_release_the_original_quarantine():
    plan = admission.cost_plan()
    assert plan["max_before_one_more_reservation"] == "0.463568000"
    assert plan["quote"]["automatic_retries"] == 0
    assert plan["quote"]["model"] == "deepseek-flash"
    assert plan["fresh_tariff_required"] and not plan["provider_enabled"]
    left = calibration.SUBLIMIT - costs.RESERVE
    assert counter.guard("practice", left, 0) == costs.RESERVE
    with pytest.raises(Stop):
        counter.guard("practice", left + 1, 0)
    remaining = costs.LIMIT - costs.PEAK_OBSERVED - costs.RESERVE - left
    assert counter.guard("study", remaining, left) == costs.RESERVE
    with pytest.raises(Stop):
        counter.guard("study", remaining + 1, left)
    with pytest.raises(Stop):
        counter.guard("study", remaining, None)
    assert not costs.fits(0, 0, 0, costs.LIMIT)
    assert not costs.fits(costs.PEAK_OBSERVED - 1, 0, 0, costs.LIMIT)


def test_unsupported_arguments_do_not_unlock_a_sender():
    for mode in ("execute", "paid", "approve", "inspect-secret", "resume", "balance"):
        with pytest.raises(Stop):
            review.report(mode)


def test_preserve_grade_ties_and_delivery_differences():
    from cloud.codex.p23 import readout
    from tests.unit.test_p23_matrix import fixture

    study = fixture("study")
    descriptive = readout.summarize("study", study)
    b_v = descriptive["b_v_later"]
    assert b_v["pairs"] == b_v["both"] + b_v["neither"] == 12
    assert b_v["same_start"] == 12 and b_v["same_delivery"] == 0
    assert descriptive["failed_despite_both_public_checks"] == 6
    assert sum(v["slots"] for v in descriptive["memory_by_receipt"].values()) == 32
    assert descriptive["round_three_old_rule_outputs"] == dict(N=2, G=2, V=0, B=0)
    # A changed outcome must not be inferred from the verification arm itself.
    trial = next(
        k
        for k in plan.schedule("study")
        if k["arm"] == "V"
        and k["step"] > 1
        and study[k["number"] - 1]["decisions"][-1] == "reference"
    )
    study[trial["number"] - 1]["decisions"][-1] = "fault"
    assert readout.summarize("study", study)["b_v_later"]["left_only"] == 1
    with pytest.raises(ValueError):
        readout.summarize("study", study[:-1])


def test_calibration_is_not_included_in_later_pair_comparison():
    from cloud.codex.p23 import readout
    from tests.unit.test_p23_matrix import fixture

    data = readout.summarize("practice", fixture("practice"))
    assert "b_v_later" not in data
    assert data["comparisons"]["B_V"]["pairs"] == 2
    assert data["comparisons"]["B_G"]["left_only"] == 2
    assert data["failed_despite_both_public_checks"] == 0
    assert data["memory_by_receipt"]["accepted"]["slots"] == 2


def test_signed_inputs_are_checked_on_both_sides_of_the_review(monkeypatch):
    checks = iter([review.STAMP, "changed"])
    monkeypatch.setattr(review, "signature", lambda: next(checks))
    monkeypatch.setattr(review.previous, "report", lambda mode: old())
    monkeypatch.setattr(review, "preparation", dict)
    monkeypatch.setattr(review.trial, "identity", lambda: review.CONTROLLER)
    monkeypatch.setattr(review, "migration", dict)
    monkeypatch.setattr(review, "closed", lambda code: {})
    with pytest.raises(Stop, match="CHANGED_DURING_REVIEW"):
        review.report("plan")


def test_invalid_public_evidence_yields_only_a_refusal(monkeypatch, capsys):
    monkeypatch.setattr(review, "disconnected", lambda: None)
    monkeypatch.setattr(review, "signature", lambda: "incorrect")
    monkeypatch.setattr(review.sys, "argv", ["review.py", "review"])
    assert review.main() == 1
    assert capsys.readouterr().out == '{"status":"INVALID","authorized":false}\n'


@pytest.mark.parametrize(
    "field,value",
    [
        ("model", "a-different-model"),
        ("route", "https://other.invalid/"),
        ("status", "SEND"),
        ("prior_slots_reused", True),
        ("one_at_a_time", False),
        ("automatic_retries", 1),
        ("calibration_subcap", "1.250000001"),
        ("must_reprice", False),
    ],
)
def test_reject_proposals_that_expand_or_redirect_the_original_scope(monkeypatch, field, value):
    plan = admission.proposal.plan()
    monkeypatch.setattr(admission.proposal, "plan", lambda: plan | {field: value})
    with pytest.raises(Stop):
        admission.cost_plan()
