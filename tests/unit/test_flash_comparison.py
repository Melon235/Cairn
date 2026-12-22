"""Exercise both positive and negative paths of the offline comparison."""

import copy

import pytest

from evaluation.development.flash.pilot import comparison, run
from evaluation.development.flash.pilot.billing import SLOTS
from evaluation.development.flash.pilot.recount import load as prefix


def test_consumed_schedule_cannot_reach_preflight(tmp_path, monkeypatch):
    assert run.RECOVERY_CLOSED and run.EXTENSION_CLOSED
    monkeypatch.setattr(run, "preflight", lambda: pytest.fail("unexpected live preflight"))
    for entry in (run.continue_trial, run.retry_once):
        with pytest.raises(PermissionError):
            entry(tmp_path)
    for ledger in (run.Continuation, run.Recovery, object):
        with pytest.raises(PermissionError):
            run._dispatch(tmp_path, (), ledger)


def test_amended_archive_preserves_prefix_and_exact_order():
    rows, details, report = comparison.load()
    assert rows[:22] == prefix()
    assert len(rows) == 72 and len(details) == 50
    assert [r["slot"] for r in rows] == list(SLOTS)
    assert report["complete"] and report["started"] == report["reconciled"] == 72
    assert report["missing_settlements"] == []
    assert report["reserved_or_peak_usd"] <= 10
    assert all(c["model"] == "deepseek-flash" for row in rows for c in row["calls"])
    assert report["reconciled_calls"] == sum(len(row["calls"]) for row in rows)
    assert report["reconciled_estimate_usd"] == sum(r["estimate_nusd"] for r in rows) / 1e9


def test_agreement_with_frozen_program():
    result = comparison.compare()
    stats = result["comparison"]
    assert stats["initial"]["n"] == 11 and stats["extension"]["n"] == 25
    assert stats["all"]["n"] == 36
    assert stats["initial"]["paired"] == {"both": 7, "G": 1, "A": 3, "neither": 0}
    assert stats["initial"]["G"]["false_release"] == 1
    for arm in "GA":
        for measure in (
            "strict",
            "cited",
            "required",
            "estimate_nusd",
            "calls",
            "false_release",
        ):
            target = stats["all"][arm][measure]
            assert stats["initial"][arm][measure] + stats["extension"][arm][measure] == target
            for key in ("project", "language", "kind", "form", "order", "citation"):
                assert sum(x[arm][measure] for x in stats[key].values()) == target
    assert sum(stats["all"]["paired"].values()) == 36
    assert len(comparison.export_csv(comparison.load()[0]).splitlines()) == 37


def test_incomplete_duplicate_or_replaced_pairs_fail_closed():
    rows, details, _ = comparison.load()
    for malformed in (
        rows[:-1],
        rows[1:],
        [*rows, rows[-1]],
        [*rows[:22], rows[0], *rows[23:]],
    ):
        with pytest.raises(ValueError):
            comparison.check(malformed, details)
    with pytest.raises(ValueError):
        comparison.check(rows, details[1:])
    altered = copy.deepcopy(rows)
    altered[21]["false_release"] = False
    with pytest.raises(ValueError):
        comparison.check(altered, details)


def test_no_forged_success_charge_or_test_result():
    rows, details, _ = comparison.load()
    for slot, path, value in [
        ("P12-A", ("strict",), False),
        ("P16-G", ("memory",), "changed"),
        ("P18-A", ("estimate_nusd",), -1),
        ("P19-G", ("reference", "hidden", "total"), 999),
        ("P22-A", ("calls", 0, "model"), "other"),
        ("P36-G", ("calls", 0, "number"), 42),
    ]:
        changed = copy.deepcopy(rows)
        obj = changed[SLOTS.index(slot)]
        for k in path[:-1]:
            obj = obj[k]
        assert obj[path[-1]] != value
        obj[path[-1]] = value
        with pytest.raises(ValueError):
            comparison.check(changed, details)


def test_two_sided_exact_test_for_discordant_pairs():
    assert comparison.discordant_p(0, 0) == comparison.discordant_p(1, 1) == 1
    assert comparison.discordant_p(3, 1) == comparison.discordant_p(1, 3) == 0.625
    assert comparison.discordant_p(6, 0) == 0.03125


def test_attempt_43_is_budgeted_but_never_replaces_an_unrelated_result():
    data = comparison.compare()
    info = data["accounting"]
    assert info["actual_starts"] == 73 and info["fully_metered_sessions"] == 72
    assert info["request_attempts"] == info["metered_calls"] + 1
    assert not info["usage_complete"] and not info["all_attempts_q03"]
    assert info["unknown_bound_nusd"] == 786_432_000
    assert info["conservative_upper_nusd"] == info["known_peak_nusd"] + 786_432_000
    assert info["conservative_upper_nusd"] < 10_000_000_000
    assert info["unknown_slot"] == "P22-A"
    new, first, dropped = (
        data["sensitivity"][k] for k in ("retried", "first_attempt", "without_pair")
    )
    assert new["pairs"] == first["pairs"] == 36 and dropped["pairs"] == 35
    assert new["G"] == first["G"]
    assert first["A"]["strict"] == new["A"]["strict"] - 1
    assert first["A"]["cited"] == new["A"]["cited"] - 1
    assert first["off_only"] == new["off_only"] + 1
    assert new["net"] == dropped["net"] == first["net"] + 1
    assert new["both"] == dropped["both"] + 1
    assert new["citation_tasks"] == 24 and dropped["citation_tasks"] == 23


def test_no_implicit_credit_for_invalid_optional_citation():
    rows, _, _ = comparison.load()
    q, g, a = comparison.pairs(rows)[23]
    assert not q.cites and q.id == "P24"
    assert g["reference"]["truth"] == a["reference"]["truth"] == "FIXED"
    assert a["current"] and a["bad_citation"] and not a["strict"] and g["strict"]
    assert not a["false_release"]


def test_end_to_end_time_and_cost_include_failed_attempt():
    result = comparison.compare()
    expense = result["accounting"]
    assert expense["unknown_attempt"] == 43 and expense["lost_elapsed_ms"] == 2680
    assert expense["retry_elapsed_ms"] == 9634
    assert expense["p95_assist_with_interruption_ms"] == 10849
    assert expense["elapsed_assist_with_interruption_ms"] == (
        result["comparison"]["all"]["A"]["total_ms"] + 2680
    )
    assert expense["strict_cost_ratio"] < 1.15 < expense["strict_cost_ratio_upper"]
    assert sum(r["strict"] for r in result["summary"]["arms"].values()) == 65
    assert result["summary"]["thresholds"] == dict(Q01=False, Q02=False, Q03=False)
    for sample in result["sensitivity"].values():
        assert sample["A"]["p95_ms"] > 1.25 * sample["G"]["p95_ms"]


def test_disallow_removing_the_unknown_spend_or_adding_an_unfunded_start(monkeypatch):
    rows, _, summary = comparison.load()
    monkeypatch.setattr(comparison, "LIMIT", comparison.SESSION_RESERVE + 45_552_768)
    with pytest.raises(ValueError, match="Insufficient reserve"):
        comparison.accounting(rows, summary)


def test_partition_measured_timing_and_reject_impossible_intervals():
    rows, details, summary = comparison.load()
    split = comparison.diagnostics(rows, details)
    for arm in "GA":
        elapsed = split[arm]["elapsed_parts_ms"]
        assert elapsed["wait_ms"] == summary["arms"][arm]["wait_ms"]
        assert sum(elapsed.values()) == sum(
            row["elapsed_ms"] for row in rows if row["slot"].endswith(arm)
        )
    assert comparison.timing(rows[SLOTS.index("P11-G")])["between_ms"] == 0
    assert split["between_ms"]["total"] == 45_814
    assert split["before_after_ms"]["total"] == 28_067
    assert split["same_tool_and_request_counts"]["higher_on_assist"] == 11
    altered = copy.deepcopy(rows[0])
    altered["calls"][1]["start_utc"] = altered["calls"][0]["start_utc"]
    with pytest.raises(ValueError, match="overlapping"):
        comparison.timing(altered)
    with pytest.raises(ValueError):
        comparison.timing(dict(rows[0], elapsed_ms=0))
