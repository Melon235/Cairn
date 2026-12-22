"""Receipt-free guard checks on fabricated rows only."""

import json

import pytest

from evaluation.development.flash.multifile import resume
from evaluation.development.flash.multifile.ledger import SCHEDULE, SESSION_RESERVE
from evaluation.development.flash.multifile.review_stop import initial


def test_no_start_without_bound_data(tmp_path):
    with pytest.raises(ValueError):
        initial(tmp_path)
    with pytest.raises(ValueError):
        resume.Remainder(tmp_path)
    assert not list(tmp_path.iterdir())


def test_remainder_charges_prior_starts_and_rejects_second_open(tmp_path, monkeypatch):
    rows = [{"held": 1000}] * 22
    monkeypatch.setattr(resume, "initial", lambda path: rows)
    journal = resume.Remainder(tmp_path)
    assert journal.started == journal.done == 22
    assert not journal.retried and journal.used == 22000
    for slot in SCHEDULE[:22]:
        with pytest.raises(PermissionError):
            journal.reserve(slot)
    assert not list(tmp_path.iterdir())
    with pytest.raises(PermissionError):
        journal.reserve("M08-B", retry=True)
    lease = journal.reserve("M08-B")
    assert json.loads(lease.read_bytes())["attempt"] == 23
    assert journal.used == 22000 + SESSION_RESERVE
    with pytest.raises(PermissionError):
        journal.reserve("M08-B")
    assert journal.settle("M08-B", [], 10)["reason"] == "accounting"
    assert journal.stop
    with pytest.raises(PermissionError):
        journal.reserve("M08-A")
