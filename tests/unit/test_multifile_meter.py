"""Offline checks of the per-request boundary and the global and per-slot retry limits."""

import json

import pytest

from evaluation.development.flash.multifile import request_account as accounting
from evaluation.development.flash.multifile import request_run
from evaluation.development.flash.multifile.request_account import (
    CAP,
    LIMIT,
    SCHEDULE,
    reserved,
)


def start():
    return {
        "starts": 65,
        "completed": 60,
        "retry_due": True,
        "retried": ["M18-B", "M19-A", "M19-B", "M20-B"],
        "lost": ["M18-B", "M19-A", "M19-B", "M20-B", "M21-G"],
        "upper_nusd": 3_989_402_880,
        "attempted_requests": 277,
        "settled_requests": 272,
        "known_estimate_nusd": 28_621_440,
        "known_peak_nusd": 57_242_880,
        "unknown_cap_nusd": 5 * CAP,
        "peak_held_nusd": 9_493_631_688,
    }


@pytest.fixture
def journal(tmp_path, monkeypatch):
    monkeypatch.setattr(request_run, "verify_prefix", lambda _: start())
    monkeypatch.setattr(accounting, "reviewed", lambda _: start())
    (tmp_path / "meter").mkdir()
    return request_run.Metered(tmp_path)


def submit(book, *, missing=False, change=False):
    slot = SCHEDULE[book.done]
    path = book.reserve(slot, retry=book.retry_due)
    baseline = json.loads(path.read_bytes())["previous_nusd"]
    assert book.used == baseline + CAP
    events = []
    for n in range(1, 2 if missing else 9):
        events.append(
            dict(
                type="request",
                n=n,
                begin=1797740000000 + n * 1250,
                kind="main",
                bytes=100,
                recall=30,
                carried=0,
                delivered=[],
            )
        )
        if missing:
            events.append(dict(type="unsettled", n=n, status=0, code="unknown"))
            events.append(dict(type="halt", reason="transport"))
        else:
            events.append(
                dict(
                    type="settled",
                    n=n,
                    status=200,
                    elapsed=250,
                    why="end_turn",
                    model="deepseek-flash",
                    usage=dict(input_tokens=10, output_tokens=10),
                )
            )
    charge = None if missing else [dict(peak_nusd=15_000)] * 8
    wire = reserved(baseline, charge)
    if change:
        wire[0]["reserve"] -= 1
    (book.folder / "meter" / (path.stem + ".jsonl")).write_text(
        "".join(json.dumps(value) + "\n" for value in wire)
    )
    a = None if missing else dict(overflow=False, hard_violation=False)
    row = book.settle(slot, events, 11500, a)
    assert book.used == baseline + (CAP if missing else 120_000)
    return row


def test_max_119_starts_including_first_65(journal):
    rows = [{}] * 65
    for i in range(60, 108):
        if i in range(61, 67):
            rows.append(submit(journal, missing=True))
        rows.append(submit(journal))
    assert journal.started == 119 and journal.extras == 11
    assert journal.done == 108 and not journal.pending and not journal.retry_due
    bill = accounting.final_bill(rows)
    assert bill["upper_nusd"] == journal.used == 11 * CAP + 57_242_880 + 48 * 120_000
    assert bill["peak_held_nusd"] <= LIMIT and len(bill["lost"]) == 11
    assert bill["starts"] == 119 and bill["settled_requests"] == 272 + 48 * 8
    with pytest.raises(ValueError):
        journal.reserve(SCHEDULE[-1])
    rows[-1]["meter"][1]["charge"] += 1
    with pytest.raises(ValueError):
        accounting.final_bill(rows)


def test_partial_hold_is_not_an_eight_call_refund(journal):
    assert submit(journal)["held"] == 120000
    assert journal.used == 3_989_522_880
    assert reserved(LIMIT - CAP, [dict(peak_nusd=5)])[0]["ceiling"] == LIMIT
    with pytest.raises(ValueError):
        reserved(LIMIT - CAP, [dict(peak_nusd=5)] * 2)
    journal.used = LIMIT - CAP + 1
    with pytest.raises(ValueError):
        journal.reserve(SCHEDULE[journal.done])


def test_reject_repeated_interruption(journal):
    with pytest.raises(ValueError):
        submit(journal, missing=True)
    assert journal.stop and journal.pending and journal.used == 3_989_402_880 + CAP


def test_reject_meter_disagreement(journal):
    with pytest.raises(ValueError):
        submit(journal, change=True)
    assert journal.stop and journal.pending
