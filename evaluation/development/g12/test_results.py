"""Read-only tamper tests for copies of the published G12 projection.

Raw artifact integrity, independent review, and the exact replays are checked separately.
"""

import importlib.util
import io
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("g12_results", HERE / "check_results.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


@pytest.fixture
def published():
    with (HERE / "pairs.csv").open(encoding="utf-8", newline="") as source:
        table = audit.read_table(source)
    return audit.history.read("results.json"), audit.history.read("summary.json"), table


def test_complete_paired_projection(published):
    result = audit.check(*published)
    assert sum(len(ids) for ids in result["paired"].values()) == 12
    assert bool(result["paired"]["unknown"]) == (result["net_pp"] is None)


def test_exchange_trial_positions(published):
    rows = published[0]["trials"]
    rows[0], rows[1] = rows[1], rows[0]
    with pytest.raises(AssertionError):
        audit.check(*published)


@pytest.mark.parametrize(
    "field,value",
    [
        ("qualified", False),
        ("submitted", False),
        ("elapsed_ns", 1_500_000_000_001),
        ("report_accepted", False),
    ],
)
def test_first_delivery_evidence(published, field, value):
    row = next(r for r in published[0]["trials"] if r["qualified"] and r["report_accepted"])
    row[field] = value
    with pytest.raises(AssertionError):
        audit.check(*published)


def test_valid_timing_does_not_override_limit(published):
    row = next(r for r in published[0]["trials"] if r["qualified"])
    row["elapsed_ns"] = 1_500_000_000_001
    row["seconds"]["delivery"] = 1500.0
    row["seconds"]["receipt"] = 1501.0
    with pytest.raises(AssertionError):
        audit.check_row(
            row,
            audit.history.read("minimum.json")[row["case"]],
            audit.history.read("calibration.json")[row["case"]],
        )


def test_seal_does_not_imply_durable_receipt(published):
    row = next(r for r in published[0]["trials"] if r["closure"]["archive"])
    row["closure"]["recovered"] = False
    with pytest.raises(AssertionError):
        audit.check(*published)


def test_cannot_erase_failure_by_claiming_an_infrastructure_fault(published):
    row = next(r for r in published[0]["trials"] if r["qualified"] is False)
    row["disposition"]["fault"] = "infrastructure"
    with pytest.raises(AssertionError):
        audit.check(*published)


def test_minimum_node_must_be_complete(published):
    node = next(
        n
        for r in published[0]["trials"]
        for n in r["minimum"]["nodes"].values()
        if n["green"] > 1
    )
    node["ran"] -= 1
    with pytest.raises(AssertionError):
        audit.check(*published)


@pytest.mark.parametrize("change", ["foreign", "duplicate", "uncompared", "disagreement"])
def test_assertion_must_be_eligible(published, change):
    block = next(r["assertions"] for r in published[0]["trials"] if r["assertions"]["gap"])
    values = block["catches"]["gap"]
    if change == "foreign":
        values.append("tests.foreign::test_not_run")
    elif change == "duplicate":
        values.append(values[0])
    elif change == "uncompared":
        block["compared"].remove("gap")
    elif change == "disagreement":
        block["disagreements"].append(values[0])
    with pytest.raises(AssertionError):
        audit.check(*published)


def test_advice_without_confirmed_test_cannot_claim_gap(published):
    row = next(r for r in published[0]["trials"] if r["arm"] == "B")
    row["guidance"]["confirmed_gap_cases"] = row["guidance"]["final_differences"] + 1
    with pytest.raises(AssertionError):
        audit.check(*published)


@pytest.mark.parametrize(
    "path",
    [
        "both_pass.delivery.n",
        "handover.first_discriminating.n",
        "by_group.X.A.self_tests.rework.sum",
        "arms.B.time.locate.median",
        "arms.B.issued_receipts.recovered",
        "arms.A.usage.covered",
        "arms.A.caught.sum",
        "arms.B.legacy_caught.sum",
    ],
)
def test_secondary_measures_rebuilt_from_rows(published, path):
    _, section, _ = published
    *parents, key = path.split(".")
    for name in parents:
        section = section[name]
    section[key] += 1
    with pytest.raises(AssertionError):
        audit.check(*published)


@pytest.mark.parametrize("replacement", ["", "qualified_A,"])
def test_reject_truncated_and_duplicate_columns(replacement):
    csv = (HERE / "pairs.csv").read_text(encoding="utf-8")
    with pytest.raises(AssertionError):
        audit.read_table(io.StringIO(csv.replace("qualified_B,", replacement, 1)))


@pytest.mark.parametrize(
    "column",
    [
        "pair",
        "assertions_detected_A",
        "minimum_green_B",
        "delivery_B_minus_A_s",
        "rework_A",
        "tools_B",
    ],
)
def test_exported_cells_match_trials(published, column):
    published[2][0][column] = "wrong"
    with pytest.raises(AssertionError):
        audit.check(*published)
