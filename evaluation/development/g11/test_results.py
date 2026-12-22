"""Post-run checks against copies of the public projection. Never edit the frozen inputs."""

import importlib.util
import io
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("g11_results", HERE / "check_results.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


@pytest.fixture
def published():
    with (HERE / "pairs.csv").open(encoding="utf-8", newline="") as source:
        table = audit.read_table(source)
    return audit.history.read("results.json"), audit.history.read("summary.json"), table


def test_published_tables_preserve_all_pairs_and_unavailable_net(published):
    result = audit.check(*published)
    assert result["net_pp"] is None
    assert len(result["paired"]["unknown"]) == 4


@pytest.mark.parametrize("field,value", [("qualified", False), ("qualified", True)])
def test_automatic_approval_block_cannot_be_scored(published, field, value):
    result, _, _ = published
    missing = next(r for r in result["trials"] if not r["submitted"])
    missing[field] = value
    with pytest.raises(AssertionError):
        audit.check(*published)


def test_no_numeric_gain_with_incomplete_pairs(published):
    result, _, _ = published
    result["aggregate"]["net_pp"] = 8.33
    with pytest.raises(AssertionError):
        audit.check(*published)


def test_breaking_a_parameter_group_cannot_preserve_green_credit(published):
    result, _, _ = published
    node = next(
        n for r in result["trials"] for n in r["minimum"]["nodes"].values() if n["green"] > 1
    )
    node["ran"] -= 1
    with pytest.raises(AssertionError):
        audit.check(*published)


def test_summary_and_csv_cells_checked_independently(published):
    _, summary, table = published
    summary["arms"]["B"]["caught"]["sum"] += 1
    with pytest.raises(AssertionError):
        audit.check(*published)
    summary["arms"]["B"]["caught"]["sum"] -= 1
    next(r for r in table if not r["delivery_B_s"])["delivery_B_s"] = "0.0"
    with pytest.raises(AssertionError):
        audit.check(*published)


@pytest.mark.parametrize(
    "path",
    [
        "both_pass.delivery.n",
        "handover.first_discriminating.total",
        "by_group.X.A.self_tests.rework.sum",
        "arms.B.time.locate.median",
        "arms.A.usage.tokens.total_tokens",
    ],
)
def test_secondary_costs_rebuilt_from_public_rows(published, path):
    _, section, _ = published
    *parents, key = path.split(".")
    for name in parents:
        section = section[name]
    section[key] += 1
    with pytest.raises(AssertionError):
        audit.check(*published)


@pytest.mark.parametrize("replacement", ["", "qualified_A,"])
def test_truncated_or_duplicate_columns_are_rejected(replacement):
    csv = (HERE / "pairs.csv").read_text(encoding="utf-8")
    with pytest.raises(AssertionError):
        audit.read_table(io.StringIO(csv.replace("qualified_B,", replacement, 1)))
