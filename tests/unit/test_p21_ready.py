"""The only possible review outcomes are HOLD or INVALID."""

import copy
import json
import sys

import pytest

from cloud.codex.p20.p21 import costs
from cloud.codex.p21 import calibration, core, ready


def coverage(**args):
    base = dict(
        history=costs.PEAK_OBSERVED,
        other=0,
        settled=0,
        open_calibration=0,
        ceiling=costs.LIMIT,
        subcap=calibration.SUBLIMIT,
    )
    return calibration.example_coverage(**(base | args))


def test_never_uses_a_dry_ticket_as_a_live_assignment():
    plan = calibration.report()
    assert plan["authorized"] is plan["scored"] is plan["automatic_start"] is False
    assert plan["account_queries"] == plan["model_requests"] == plan["limits"]["retries"] == 0
    assert plan["status"] == "PROPOSAL_ONLY"
    cells = plan["cells"]
    assert [c["order"] for c in cells] == list(range(1, 7))
    assert {c["ticket"] for c in cells} == {"K1", "K2"}
    assert (
        [c["arm"] for c in cells[:3]] == [c["arm"] for c in reversed(cells[3:])] == list("NGB")
    )
    assert plan["aggregate"] == {"sessions": 6, "requests": 144, "output": 147456}
    assert [r["room_for_reservation"] for r in plan["examples"]] == [True, True, True, False]


def test_both_caps_and_disjoint_coverage():
    limit = calibration.SUBLIMIT - costs.RESERVE
    assert coverage(settled=limit)
    assert not coverage(settled=limit + 1)
    assert not coverage(settled=limit, open_calibration=1)
    assert coverage(settled=limit - 30, open_calibration=30)
    rest = costs.LIMIT - costs.RESERVE - costs.PEAK_OBSERVED
    assert coverage(other=rest)
    assert not coverage(other=rest, settled=1)
    assert not coverage(other=rest, open_calibration=1)
    assert not coverage(other=rest, ceiling=costs.LIMIT - 1)
    assert not coverage(subcap=costs.RESERVE - 1)
    assert not coverage(subcap=calibration.SUBLIMIT + 1)
    assert not coverage(ceiling=costs.LIMIT + 1)
    assert not coverage(history=costs.PEAK_OBSERVED - 1)


@pytest.mark.parametrize(
    "key", ["history", "other", "settled", "open_calibration", "ceiling", "subcap"]
)
@pytest.mark.parametrize("value", [True, False, None, 10.0, -1, "1"])
def test_unknown_or_imprecise_stops(key, value):
    assert not coverage(**{key: value})


def test_reader_and_evidence_chain():
    report = ready.report()
    assert ready.signature() == report["evidence"] == ready.STAMP
    assert report["status"] == "HOLD" and not report["authorized"]
    assert report["previous"] == dict(
        start="START_CONSUMED", original_pending=38, retry=False, live_history_verified=False
    )
    assert report["retrieval"]["external_review"] is False
    assert not report["tasks"]["eligible_for_future_scoring"]
    assert report["recovery"]["hosts"] == 1
    assert report["recovery"]["projection"]["restored"] == 36
    assert report["recovery"]["projection"]["replayed"] == 72
    assert report["recovery"]["interrupted_after_export"] is True
    assert report["recovery"]["verified_physical_isolation"] is False
    assert report["offline"]["practice"]["count"] == 6
    assert report["offline"]["dress"]["count"] == 72
    assert not report["calibration_authorized"]
    assert report["runtime_verified_on_target"] is report["provider_connection_tested"] is False
    assert report["budget"] == dict(
        currency="USD",
        hard_limit="10.000000000",
        per_request_reserve="0.786432000",
        proposed_subset="1.250000000",
        reconciled=False,
        calibration_retries=0,
        formal_retries=6,
    )
    assert len(report["required_before_any_paid_calibration"]) == 7
    assert len(report["required_before_formal"]) == 2


@pytest.mark.parametrize(
    "mode", [[], ["launch"], ["allow"], ["review", "yes"], ["override", "paid"]]
)
def test_no_switches(monkeypatch, capsys, mode):
    monkeypatch.setattr(ready, "disconnected", lambda: None)
    monkeypatch.setattr(sys, "argv", ["entry", *mode])
    assert ready.main() == 1
    assert json.loads(capsys.readouterr().out) == {"status": "INVALID", "authorized": False}


def test_manifest_mismatch(monkeypatch):
    monkeypatch.setattr(ready, "STAMP", core.ZERO)
    with pytest.raises(core.Stop, match="CHANGED_INPUT"):
        ready.report()


@pytest.mark.parametrize(
    "key",
    [
        "retries",
        "previous_claim",
        "retry_allowed",
        "remaining",
        "cap_usd",
        "external_requests",
        "account_queries",
        "live_history_verified",
    ],
)
def test_bad_baseline(monkeypatch, key):
    old = copy.deepcopy(ready.admission.report())
    old["max_requested_retries" if key == "retries" else key] = None
    monkeypatch.setattr(ready.admission, "report", lambda: old)
    with pytest.raises(ValueError):
        ready.report()


def test_budget_time_and_scope_match_evidence():
    report = calibration.report()
    assert report["route"] == "https://api.deepseek.com/anthropic/v1/messages"
    assert report["api_version"] == "2023-06-01"
    assert report["fallback"] is report["auto_retries"] is report["reconciled"] is False
    assert report["quote"]["model"] == "deepseek-flash"
    assert report["quote"]["thinking"] == "disabled"
    assert report["limits"]["concurrent"] == 1 and not report["limits"]["follow_redirects"]
    assert report["limits"]["changes"] == 32 and report["limits"]["checks"] == 2
    assert report["limits"]["bytes"] == 131072 and report["limits"]["model_seconds"] == 1200
    assert report["aggregate"]["requests"] == 6 * report["limits"]["requests"]
    assert report["aggregate"]["output"] == 6 * report["limits"]["output"]
    assert report["proposed_calibration_cap"] == "1.250000000"
    assert report["reservation"] == "0.786432000"
    assert report["cumulative_cap"] == "10.000000000"


@pytest.mark.parametrize("key", ["miss", "hit", "output"])
def test_changed_prices_cannot_be_blended(monkeypatch, key):
    monkeypatch.setitem(calibration.QUOTE["peak_nusd"], key, 0)
    with pytest.raises(core.Stop):
        calibration.report()


def test_abort_when_evidence_changes_during_review(monkeypatch):
    reads = iter([ready.STAMP, core.ZERO])
    monkeypatch.setattr(ready, "signature", lambda: next(reads))
    with pytest.raises(core.Stop, match="INPUT_CHANGED_DURING_REVIEW"):
        ready.report()


@pytest.mark.parametrize(
    "args,ci",
    [([], False), (["review", "approve"], False), (["enable"], False), (["plan"], True)],
)
def test_bad_arguments_stop_before_namespace(args, ci):
    import subprocess

    env = {"PATH": "/usr/bin:/bin"}
    if ci:
        env["GITHUB_ACTIONS"] = "true"
    result = subprocess.run(
        ["bash", core.HERE / "ready.sh", *args],
        env=env,
        capture_output=True,
        timeout=5,
    )
    assert result.returncode == 1 and not result.stderr
    assert json.loads(result.stdout) == {"status": "INVALID", "authorized": False}


def test_proposal_does_not_share_mutable_quote():
    copy_of_plan = calibration.report()
    copy_of_plan["quote"]["peak_nusd"]["miss"] = 0
    assert calibration.report()["quote"]["peak_nusd"]["miss"] == 300


def test_approval_cannot_be_inserted_by_a_modified_proposal(monkeypatch):
    invalid = dict(calibration.report(), authorized=True)
    monkeypatch.setattr(calibration, "report", lambda: invalid)
    with pytest.raises(core.Stop, match="PROPOSAL_SCOPE"):
        ready.report()
