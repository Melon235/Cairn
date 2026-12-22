"""Only synthetic charge receipts. No host, network or actual authorization."""

import json

import pytest

from evaluation.development.flash.multifile import remaining
from evaluation.development.flash.multifile.accounting import reconcile
from evaluation.development.flash.multifile.ledger import (
    LIMIT,
    RESERVE_PER_REQUEST,
    SCHEDULE,
    SESSION_RESERVE,
)


def missing(n=1, status=0):
    return [
        dict(type="request", n=n, kind="main", bytes=100, recall=30, carried=0, delivered=[]),
        dict(type="unsettled", n=n, status=status),
        dict(type="halt", reason="transport"),
    ]


def receipt():
    return [
        missing()[0] | dict(begin=1797740000000),
        dict(
            type="settled",
            n=1,
            model="deepseek-flash",
            status=200,
            elapsed=300,
            why="end_turn",
            usage=dict(input_tokens=50, output_tokens=25),
        ),
    ]


def assessed():
    return dict(hard_violation=False, overflow=False, final=dict(strict=False))


@pytest.fixture
def journal(monkeypatch, tmp_path):
    monkeypatch.setattr(
        remaining,
        "stopped",
        lambda path: dict(
            starts=56,
            completed=54,
            upper_nusd=1_624_627_908,
            retry_due=True,
            retried=["M18-B"],
        ),
    )
    return remaining.Completion(tmp_path)


def test_completion_at_most_four_distinct_retries(journal):
    for old in SCHEDULE[:54]:
        with pytest.raises(PermissionError):
            journal.reserve(old)
    with pytest.raises(PermissionError):
        journal.reserve("M19-A")
    for i in range(54, 108):
        slot = SCHEDULE[i]
        if i in (59, 104):
            journal.reserve(slot)
            failed = journal.settle(slot, missing(), 1300)
            assert failed["held"] == RESERVE_PER_REQUEST
            assert not journal.stop and journal.retry_due
        lease = journal.reserve(slot, retry=journal.retry_due)
        assert json.loads(lease.read_bytes())["held"] == SESSION_RESERVE
        with pytest.raises(PermissionError):
            journal.reserve(slot)
        journal.settle(slot, receipt(), 1900, assessed())
    assert journal.extras == 4 and journal.started == 112 and journal.done == 108
    assert journal.used == 1_624_627_908 + 2 * RESERVE_PER_REQUEST + 54 * 45_000
    with pytest.raises(PermissionError):
        journal.reserve("M36-A")


@pytest.mark.parametrize("case", ["duplicate", "fifth", "nonfirst", "http", "usage", "tools"])
def test_no_retry_for_other_failures(journal, case):
    slot = SCHEDULE[journal.done]
    journal.reserve(slot, retry=True)
    if case != "duplicate":
        journal.settle(slot, receipt(), 1600, assessed())
        if case == "fifth":
            journal.extras = 4
            journal.started += 2
        slot = SCHEDULE[journal.done]
        journal.reserve(slot)
    events = missing(2 if case == "nonfirst" else 1, 500 if case == "http" else 0)
    if case == "usage":
        events[1]["usage"] = dict(input_tokens=20)
    if case == "tools":
        events[0]["delivered"] = [dict(id="old")]
    assert journal.settle(slot, events, 1400)["held"] == SESSION_RESERVE
    assert journal.stop
    with pytest.raises(PermissionError):
        journal.reserve(slot, retry=True)


def test_reservation_never_exceeds_cap(journal):
    journal.used = LIMIT - SESSION_RESERVE + 1
    with pytest.raises(PermissionError):
        journal.reserve(SCHEDULE[54], retry=True)


def test_reconcile_all_slots_and_two_historical_caps():
    rows = []
    for i, slot in enumerate(SCHEDULE):
        if i in (51, 54, 61, 107):
            rows.append(
                dict(
                    slot=slot,
                    planned=slot,
                    attempt=len(rows) + 1,
                    open=False,
                    accounted=False,
                    elapsed_ms=2500,
                    events=missing(),
                    held=SESSION_RESERVE if i == 54 else RESERVE_PER_REQUEST,
                    reason="accounting" if i == 54 else "first_unanswered",
                )
            )
            name = slot + "-retry"
        else:
            name = slot
        rows.append(
            dict(
                slot=name,
                planned=slot,
                attempt=len(rows) + 1,
                open=False,
                accounted=True,
                elapsed_ms=8200,
                held=200,
                estimate_nusd=100,
                calls=[dict(peak_nusd=200, model="deepseek-flash")],
            )
        )
    after = reconcile(rows)
    assert after["starts"] == after["attempted_requests"] == 112
    assert after["upper_nusd"] == 4 * RESERVE_PER_REQUEST + 108 * 200
    assert after["lost"] == after["retried"] and len(after["lost"]) == 4
    assert after["peak_held_nusd"] <= LIMIT and after["known_estimate_nusd"] == 10800
    for invalid in [rows[:-1], rows[1:], rows + rows[-1:]]:
        with pytest.raises(ValueError):
            reconcile(invalid)
    rows[55]["held"] = RESERVE_PER_REQUEST
    with pytest.raises(ValueError):
        reconcile(rows)
