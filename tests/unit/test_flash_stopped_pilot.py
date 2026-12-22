"""The owner-cleared run stopped after P11-G. All operations here are offline."""

import json
from datetime import datetime

import pytest

from evaluation.development.flash.pilot import run
from evaluation.development.flash.pilot.billing import SLOTS, Journal
from evaluation.development.flash.pilot.recount import RESULTS, describe, load
from evaluation.development.flash.pilot.report import from_journal


@pytest.mark.parametrize("archive", ["published", "missing", "unrelated"])
def test_closed_schedule_blocks_a_new_journal_before_credentials(
    monkeypatch, tmp_path, archive
):
    monkeypatch.setattr(run, "preflight", lambda: "offline")
    if archive != "published":
        monkeypatch.setattr(run, "HERE", tmp_path)
    if archive == "unrelated":
        (tmp_path / "results").mkdir()
        (tmp_path / "results/run.json").write_text('{"manifest":"another-schedule"}')
    monkeypatch.delenv("CAIRN_DSH_TEST_BIN", raising=False)
    monkeypatch.delenv("CAIRN_DSN", raising=False)
    with pytest.raises(PermissionError, match="Closed pilot"):
        run.live(tmp_path / "new-journal", "owner-accepted-program-reference")
    assert not (tmp_path / "new-journal").exists()


def test_stopped_run_must_not_be_reported_as_full_results():
    counts = describe(load())
    assert counts["observed_pairs"] == {"both": 7, "G": 1, "A": 3, "neither": 0}
    assert counts["stopped_at"] == "P11-G"
    summary = counts["summary"]
    assert summary["thresholds"] == {"Q01": None, "Q02": None, "Q03": None}
    assert summary["started"] == summary["reconciled"] == 22
    assert summary["reconciled_calls"] == 58
    assert not summary["complete"] and not summary["missing_settlements"]
    g, a = counts["counts"]["G"], counts["counts"]["A"]
    assert (g["strict"], a["strict"]) == (8, 10)
    assert (g["false_release"], a["false_release"]) == (1, 0)
    assert g["required"] == a["required"] == 8 and g["cited"] == a["cited"] == 7
    assert g["estimate_nusd"] + a["estimate_nusd"] == 5_257_722


def settlements(row):
    """Replay accounting data only. This never starts a host or transport."""
    for call in row["calls"]:
        yield dict(
            type="request",
            n=call["number"],
            kind=call["kind"],
            begin=round(datetime.fromisoformat(call["start_utc"]).timestamp() * 1000),
            bytes=call["bytes"],
            recall=call["recall_bytes"],
            carried=call["tool_bytes"],
        )
        yield dict(
            type="settled",
            n=call["number"],
            status=200,
            usage=call["tokens"],
            model=call["model"],
            elapsed=call["wait_ms"],
            why=call["stop"],
        )


def test_recorded_decisions_stop_before_the_next_slot(tmp_path):
    journal = Journal(tmp_path / "offline-accounting")
    for row in load():
        journal.reserve(row["slot"])
        facts = {
            k: v
            for k, v in row.items()
            if k not in {"calls", "open", "accounted", "held", "estimate_nusd"}
        }
        journal.settle(facts, list(settlements(row)))
        assert journal.stopped == (row["slot"] == "P11-G")
    assert journal.used == 10_515_444 and journal.started == 22
    with pytest.raises(PermissionError):
        journal.reserve(SLOTS[22])
    assert from_journal(journal.folder) == json.loads((RESULTS / "summary.json").read_bytes())


def test_missing_pairs_and_incorrect_cost_are_rejected():
    rows = load()
    for incomplete in (rows[:-1], [rows[1], rows[0], *rows[2:]], [*rows, rows[0]]):
        with pytest.raises(ValueError):
            describe(incomplete)
    rows[-1]["calls"][0]["tokens"]["input_tokens"] += 1
    with pytest.raises(ValueError, match="Invalid settlement"):
        describe(rows)


def test_an_independent_stop_and_an_unsupported_citation_cannot_be_erased():
    rows = load()
    for index, altered in (
        (-1, {"false_release": False}),
        (18, {"strict": True, "bad_citation": True}),
        (0, {"source": "0" * 64}),
        (1, {"memory": "1" * 64}),
    ):
        changed = list(rows)
        changed[index] = {**rows[index], **altered}
        with pytest.raises(ValueError):
            describe(changed)
