"""Offline recount of public P1.8 attempts, coverage and independent final receipts."""

import csv
import shutil

import pytest

from cloud.codex.p18.series import HERE, HOLD, baseline, verify, verify_matrix


def test_recompute_prices_without_sending_anything():
    reference, spent, peak = baseline()
    assert (len(reference), HOLD, spent, peak) == (78, 786432000, 4731876000, 5518270500)
    assert [int(r[0]) for r in reference if r[2] == "loss"] == [1, 7, 20, 37, 57, 72]
    assert [r[2] for r in reference if r[0] == "38"] == ["checkpoint"]
    assert [r[2] for r in reference if r[0] == "72"] == ["loss", "closed"]
    assert verify_matrix() == {"FROZEN": 9, "STOPPED": 5, "CLOSED": 6}


def test_broken_handoff_cannot_be_relabelled_as_closed(tmp_path):
    path = tmp_path / "recovery.csv"
    path.write_text((HERE / path.name).read_text().replace("FROZEN", "CLOSED", 1))
    with pytest.raises(ValueError, match="Recovery matrix"):
        verify_matrix(path)


def test_three_independent_public_runs():
    assert verify() == {
        "runs": 3,
        "positions": 216,
        "attempts": 234,
        "peak_per_run_nusd": 5518270500,
        "simulated_per_run_nusd": 4731876000,
        "independently_regraded": 216,
    }


@pytest.mark.parametrize(
    ("file", "field", "value"),
    [
        ("stress", "event", "normal"),
        ("stress", "cumulative_simulated_nusd", "0"),
        ("stress", "elapsed_s", "0.0"),
        ("stress", "position", "38"),
        ("stress", "drop", ""),
        ("series", "run", "1"),
        ("series", "signer", "copy"),
        ("series", "tip", "copy"),
        ("series", "manifest", "1" * 64),
        ("series", "artifacts", "2" * 64),
        ("series", "regraded", "71"),
        ("series", "claim", "174"),
        ("series", "worker_restarts", "2"),
        ("series", "broker_restarts", "2"),
        ("series", "peak_nusd", "5500000000"),
        ("arms", "arm", "N"),
        ("arms", "checked", "23"),
        ("arms", "recalls", "0"),
    ],
)
def test_reject_tampered_run_tables(tmp_path, file, field, value):
    for name in ["series.csv", "stress.csv", "arms.csv"]:
        shutil.copyfile(HERE / name, tmp_path / name)
    path = tmp_path / (file + ".csv")
    with path.open(newline="") as f:
        rows = list(csv.DictReader(f))
    if field == "drop":
        del rows[77]
    else:
        replacement = rows[0][field] if value == "copy" else value
        assert rows[-1][field] != replacement
        rows[-1][field] = replacement
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(ValueError):
        verify(tmp_path)
