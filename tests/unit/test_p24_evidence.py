"""Reconciliation must fail if either public counts or raw, signed commitments drift."""

from copy import deepcopy

import pytest
from cryptography.exceptions import InvalidSignature

from cloud.codex.p21.core import Stop, digest, load, save
from cloud.codex.p24 import evidence as report


def dev():
    return report.record("development", "dev", report.DEVELOPMENT)


def test_anonymous_receipts_without_custodian_or_database():
    report.design()
    assert len(report.inputs()) == 32
    assert len(report.applications()) == 4
    result = report.development()
    assert result["old"]["conditions"] == 24
    assert result["history"]["outcomes"] == 112
    assert result["history"]["ambiguous_opened"] == dict(guided=16, previous=16, candidate=0)


def test_public_commitment_then_signature(tmp_path, monkeypatch):
    note = load(report.HERE / "development.json")
    note["payload"]["rows"][0]["candidate"]["rank"] = 0
    save(tmp_path / "development.json", note)
    monkeypatch.setattr(report, "HERE", tmp_path)
    with pytest.raises(Stop, match="UNPINNED"):
        dev()
    with pytest.raises(InvalidSignature):
        report.record("development", "dev", digest(note))


@pytest.mark.parametrize(
    "issue",
    [
        "missing",
        "origin",
        "history",
        "drift",
        "column",
        "order",
        "inflated",
        "suppressed",
        "outside",
        "negative",
    ],
)
def test_no_rescoring_or_double_credit_on_bad_inputs(issue):
    obj = dev()
    baseline = deepcopy(obj)
    if issue == "missing":
        obj["rows"].pop()
    elif issue == "origin":
        obj["reader"] = digest("changed")
    elif issue == "history":
        obj["history"] = obj["seal"]
    elif issue == "drift":
        obj["screen"] = not obj["screen"]
    elif issue == "column":
        obj["rows"][0]["candidate"]["correct"] = True
    elif issue == "order":
        obj["rows"] = list(reversed(obj["rows"]))
    elif issue == "inflated":
        obj["rows"][0]["candidate"]["files"] = 4
    elif issue == "suppressed":
        obj["rows"][0]["opened"] = 0
    elif issue == "outside":
        obj["rows"][0]["guided"]["size"] = 3673
    else:
        obj["rows"][0]["candidate"]["rank"] = -1
    with pytest.raises(Stop):
        report.retrieval(obj, development=True)
    assert report.retrieval(baseline, development=True)["screen"]


@pytest.mark.parametrize(
    "change", ["goal", "blocked", "answer", "ghost", "summary", "swapped", "name", "missing"]
)
def test_history_is_reconstructed_instead_of_trusting_flag(change):
    item = dev()["transitions"]
    if change == "goal":
        item["screen"] = False
    elif change == "blocked":
        item["blocked"] = 95
    elif change == "answer":
        item["rows"][0]["answer"] = False
    elif change == "ghost":
        item["rows"][-1]["candidate"]["rank"] = 1
    elif change == "summary":
        item["conditions"]["fresh"]["continue"]["opened"] = 7
    elif change == "swapped":
        item["rows"].reverse()
    elif change == "name":
        item["rows"][0]["kind"] = "missing"
    else:
        item["requests"] -= 1
    with pytest.raises(Stop):
        report.transitions(item)


def study_notes():
    from cloud.codex.p24 import review

    data = report.record("edits", "edits", review.EDITS)
    cert = report.record("checkpoints", "continuation", review.PREFIXES)
    lost = report.record("retired", "retired", report.amendment.RETIRED)
    return data, cert, lost


def test_change_tasks_do_not_count_correct_stops():
    from cloud.codex.p24 import review

    summary = report.study(review.EDITS, review.PREFIXES)
    assert summary["initial_closed"] == 78 and summary["supplemental"] == 18
    assert summary["interrupted"] == 1 and not summary["uninterrupted"]
    assert summary["remaining_offline_reservation_nusd"] == report.plan.RESERVE
    assert summary["verified_prefixes"] == [24, 48, 72, 78, 96]
    assert summary["installs_per_round"] == 96 and summary["checks_per_round"] == 1728
    assert summary["screen"] and summary["vs"]["previous"]["different"] == 0
    for name, values in summary["outcomes"].items():
        linked = name in ("previous", "candidate")
        assert values["correct_edits"] == (16 if linked else 12)
        assert values["safe_stops"] == 8
        assert values["helpful_followups"] == (4 if linked else 0)
        assert values["helpful_elsewhere"] == values["forbidden_writes"] == 0


@pytest.mark.parametrize(
    "change",
    [
        "lost",
        "released",
        "wrong_session",
        "override",
        "copy",
        "deleted",
        "swap",
        "cost",
        "defer",
        "suppressed",
        "skip",
        "inflated",
    ],
)
def test_unchangeable_interrupted_order_and_dual_prefixes(change):
    data, cert, lost = study_notes()
    if change == "lost":
        lost["retired"] = False
    elif change == "released":
        data["runs"]["held"] = 0
    elif change == "wrong_session":
        cert["retired"] = digest("other")
    elif change == "override":
        data["runs"]["supplement"] = report.policy.CONTROLLER
    elif change == "copy":
        cert["prefixes"][1] = cert["prefixes"][0]
    elif change == "deleted":
        cert["prefixes"].pop()
    elif change == "swap":
        cert["prefixes"].reverse()
    elif change == "cost":
        data["rows"][0]["shadow_nusd"] += 1
    elif change == "defer":
        data["rows"][75]["shadow_nusd"] += 1
    elif change == "suppressed":
        data["rows"].pop()
    elif change == "skip":
        lost["events"] = 1
    else:
        data["runs"]["shadow"] += 1
    if change not in ("wrong_session",):
        cert["runs"] = deepcopy(data["runs"])
    with pytest.raises(Stop):
        report.continuation(data, cert, lost)


@pytest.mark.parametrize(
    "change", ["harm", "replay", "unlinked", "stop", "grade", "provider", "missing", "digest"]
)
def test_decisions_remain_bound_to_the_delivered_tree(change):
    data, _, _ = study_notes()
    arms = data["rows"]
    if change == "harm":
        arms[0]["harm"] = True
    elif change == "replay":
        arms[-1] = arms[0]
    elif change == "unlinked":
        next(r for r in arms if r["reader"] == "unlinked")["linked"] = True
    elif change == "stop":
        next(r for r in arms if r["kind"] == "ambiguous")["written"] = True
    elif change == "grade":
        data["second"] = data["first"]
    elif change == "provider":
        arms[0]["provider_requests"] = 1
    elif change == "missing":
        arms.pop(79)
    else:
        for r in arms:
            if r["kind"] == "explicit" and r["project"] == 2:
                r["judgment"] = digest("unknown")
    with pytest.raises(Stop):
        report.decisions(data, report.applications())
