"""Even a perfect result can never authorize a request."""

from itertools import product

import pytest

from cloud.codex.p21.core import Stop
from cloud.codex.p23 import admission
from cloud.codex.p24 import plan, review


def test_all_combinations_are_offline_and_diagnostic_is_separate():
    for a, b, c, d, e in product((False, True), repeat=5):
        x = review.controls(
            {"old": {"screen": a}, "history": {"screen": b}},
            {"screen": c, "stress_clear": e},
            {"screen": d},
        )
        assert x["reader_screen"] == (a and b and c)
        assert x["primary_screen"] == (a and b and c and d)
        assert x["checks"]["supplementary"] == e
        assert set(admission.REQUIRES) <= set(x["requirements"])
        assert len(x["requirements"]) == len(admission.REQUIRES) + 5 - sum((a, b, c, d, e))
        assert x["status"] == "HOLD" and x["previous"] == plan.LEGACY
        for key in (
            "provider_enabled",
            "default_changed",
            "authorized",
            "history_released",
            "computed_with_model",
            "causal_model_gain_measured",
            "new_calibration_permission",
        ):
            assert x[key] is False
        for key in (
            "model_requests",
            "account_queries",
            "paid_usd",
            "approved_positions",
            "retries",
        ):
            assert type(x[key]) is int and x[key] == 0


@pytest.mark.parametrize("flag", ["true", 1, 0, None, {}])
def test_missing_or_coerced_flags_do_not_grant_a_pass(flag):
    with pytest.raises(Stop):
        review.controls(
            {"old": {"screen": True}, "history": {"screen": True}},
            {"screen": True, "stress_clear": True},
            {"screen": flag},
        )


@pytest.mark.parametrize("mode", ["run", "live", "--help", "fund", "send", "check-balance", ""])
def test_unknown_modes_fail_before_loading_more(monkeypatch, mode):
    monkeypatch.setattr(review, "signature", lambda: pytest.fail("mode"))
    with pytest.raises(Stop):
        review.report(mode)


def test_stamp_failure_is_terminal(monkeypatch):
    monkeypatch.setattr(review, "signature", lambda: "different")
    monkeypatch.setattr(plan, "inherited", lambda: pytest.fail("drift"))
    with pytest.raises(Stop, match="EVIDENCE"):
        review.report("review")


def test_scenario_is_neither_credit_nor_authorization():
    data = review.proposal()
    assert data["must_reprice"] and data["outstanding_risk"]
    assert data["sessions"] == {"calibration": 8, "formal": 64}
    assert data["automatic_retries"] == data["approved_positions"] == 0
    assert data["authorized"] is False
    assert data["concurrent"] == 1 and data["official_flash_only"]
    assert data["reserve_usd"] == admission.costs.money(plan.RESERVE)
    assert data["cap_usd"] == admission.costs.money(plan.BUDGET)


def test_failure_does_not_echo_diagnostics_or_return_a_partial_report(monkeypatch, capsys):
    def invalid():
        raise RuntimeError("detail intended for the local operator")

    monkeypatch.setattr(review, "disconnected", invalid)
    monkeypatch.setattr(review, "signature", lambda: pytest.fail("isolation"))
    assert review.main() == 1
    captured = capsys.readouterr()
    assert captured.out == '{"status":"INVALID","authorized":false}\n'
    assert captured.err == ""


@pytest.mark.parametrize("case", ["all", "ranking", "handover", "stress", "drift"])
def test_followup_cannot_replace_primary_or_enable_calibration(monkeypatch, case):
    gates = {k: k != case for k in ("ranking", "handover", "stress")}
    gates["retained"] = all(gates.values())
    old = {
        "evidence": plan.PREVIOUS,
        "offline": {"practice": {"positions": 8}, "study": {"positions": 64}},
    }
    stamps = iter([review.STAMP, "changed" if case == "drift" else review.STAMP])
    monkeypatch.setattr(review, "signature", lambda: next(stamps))
    monkeypatch.setattr(plan, "inherited", lambda: old)
    monkeypatch.setattr(review.evidence, "design", lambda: None)
    monkeypatch.setattr(
        review.evidence,
        "development",
        lambda: {"old": {"screen": True}, "history": {"screen": True}},
    )
    monkeypatch.setattr(
        review.evidence, "confirmations", lambda *a: {"screen": False, "stress_clear": False}
    )
    monkeypatch.setattr(review.evidence, "study", lambda *a: {"screen": True})
    monkeypatch.setattr(review.follow, "review", lambda *a: {"checks": gates})
    if case == "drift":
        with pytest.raises(Stop, match="DRIFT"):
            review.report("plan")
        return
    result = review.report("plan")
    assert result["status"] == "HOLD" and not result["authorized"]
    assert not result["primary_screen"] and not result["reader_screen"]
    assert result["revision_screen"] == (case == "all")
    assert result["proposal"]["approved_positions"] == result["approved_positions"] == 0
    assert result["retained_offline"] == {"practice": 8, "study": 64}
    assert "INDEPENDENT_EDIT_TEST_OF_SELECTED_READER" in result["requirements"]
    checks = [k for k in result["requirements"] if k.startswith("REVISION_")]
    assert checks == ([] if case == "all" else [f"REVISION_{case.upper()}_REVIEW_REQUIRED"])


def test_all_published_receipts_exclude_free_text_and_transport_details():
    from cloud.codex.p21.core import load, raw

    found = set()
    for path in review.evidence.HERE.rglob("*.json"):
        if path.name == "releases.json":
            # PyPI release provenance records have public URLs, checked separately.
            continue
        entry = load(path)
        assert set(entry) == {"public", "payload", "signature"}
        assert review.sanitized(entry) == raw(entry)
        found.add(path.relative_to(review.evidence.HERE).as_posix())
    assert {"edits.json", "retired.json", "results.json", "follow/links.json"} <= found
    assert review.publish(plan.safety()) == raw(plan.safety()).decode()


@pytest.mark.parametrize("item", ["/directory/file", "operator detail", "a\nb", "a" * 161, 1.5])
def test_no_raw_messages_or_paths_in_output(item):
    for addition in [{item: 0}, {"rows": [[item]]}]:
        with pytest.raises(Stop, match="REDACTION"):
            review.publish(plan.safety() | addition)


@pytest.mark.parametrize(
    "patch",
    [
        {"status": "READY"},
        {"authorized": 0},
        {"approved_positions": 1},
        {"account_queries": 1},
        {"paid_usd": 1},
        {"previous": plan.LEGACY | {"retry_allowed": True}},
    ],
)
def test_final_output_cannot_override_frozen_state(patch):
    with pytest.raises(Stop):
        review.publish(plan.safety() | patch)


def test_stamp_covers_both_readers_and_all_confirmation_reports(monkeypatch):
    assert review.signature() == review.STAMP
    read = review.file
    for src in [
        "src/cairn_navigation/resolve.py",
        "src/cairn_reports/example.py",
        "cloud/codex/Cloud-65.md",
        "cloud/codex/P2.4-validation.md",
        "cloud/codex/p24/results.json",
        "cloud/codex/p24/follow/challenge.json",
        "cloud/codex/p24/retired.json",
    ]:

        def changed(path, src=src):
            value = read(path)
            return value + b"\n" if path == review.ROOT / src else value

        monkeypatch.setattr(review, "file", changed)
        assert review.signature() != review.STAMP
