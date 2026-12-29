import pytest

from cloud.codex.p21.core import Stop, digest
from cloud.codex.p23 import anchor, common, readout, trial


def test_verified_study_receipts_link_the_returned_bytes_and_all_rounds():
    previous = trial.pinned("practice")
    claim = trial.pinned("study")
    report = trial.verified(
        claim, "study", trial.identity(), previous["payload"]["metrics"]["shadow_nusd"]
    )
    assert report["calibration"] == digest(previous)
    assert report["restored"] == anchor.COLD == digest(trial.pinned("cold"))
    assert trial.pinned("cold")["payload"]["anchor"] == anchor.CUT
    assert len(set(report["rounds"])) == 4
    all_rows = previous["payload"]["records"] + report["records"]
    assert len({row["closure"] for row in all_rows}) == 72
    assert all(
        row["counter"]["actual_nusd"] == row["counter"]["provider_requests"] == 0
        for row in all_rows
    )
    totals = report["metrics"]["totals"]
    assert totals["delivered"] == 64
    assert report["repeated"] == totals["drafts"] == 74
    assert totals["local_messages"] == 622
    assert totals["checks"] == 42
    assert totals["grouped"] == 1328
    assert totals["single_cases"] == 370
    assert not report["metrics"]["retries"]
    # A successful public example cannot replace a hidden installation verdict.
    meta = readout.summarize("study", report["records"])
    assert meta["b_v_later"]["pairs"] == 12
    assert meta["failed_despite_both_public_checks"] == 6
    assert totals["source_missed"] == 12


@pytest.mark.parametrize(
    "attack",
    [
        "prior",
        "old_batch",
        "wrong_receipt",
        "same_round",
        "missing",
        "claimed_success",
        "double_count",
        "forged_base",
        "charges",
        "scope_expansion",
    ],
)
def test_resigning_a_changed_study_cannot_fix_inconsistent_evidence(attack):
    data = trial.pinned("study")["payload"]
    rows = data["records"]
    earlier = trial.pinned("practice")["payload"]["metrics"]["shadow_nusd"]
    if attack == "prior":
        earlier = 0
    elif attack == "old_batch":
        data["calibration"] = anchor.FOUR
    elif attack == "wrong_receipt":
        data["restored"] = anchor.REBUILD
    elif attack == "same_round":
        data["rounds"][-1] = data["rounds"][0]
    elif attack == "missing":
        rows.pop(37)
    elif attack == "claimed_success":
        data["metrics"]["control_arithmetic"]["net"] += 1
    elif attack == "double_count":
        rows[48]["closure"] = rows[16]["closure"]
    elif attack == "forged_base":
        rows[0]["start"] = "0" * 64
    elif attack == "charges":
        rows[37]["counter"]["provider_requests"] = 1
    else:
        rows[0]["context"] = 3673
    with pytest.raises(Stop):
        trial.verified(common.attested("summary", data), "study", data["code"], earlier)


def test_the_public_anchor_is_independent_of_the_local_signature(monkeypatch):
    monkeypatch.setattr(anchor, "STUDY", "f" * 64)
    with pytest.raises(Stop, match="ANCHOR"):
        trial.pinned("study")
