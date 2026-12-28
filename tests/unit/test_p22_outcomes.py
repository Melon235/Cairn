"""A supplemental event count cannot change the first verdict."""

from copy import deepcopy

import pytest

from cloud.codex.p21.core import Stop, digest
from cloud.codex.p22 import outcomes


def group(events):
    return dict(
        verdict=dict(events=[*events, "PASS", "PASS"], exit=1, extra=0),
        counts=[dict(startTest=1, stopTest=1) for _ in range(len(events) + 2)],
    )


@pytest.mark.parametrize(
    "fault", ["unknown", "detail", "extra", "count", "type", "verdict", "group"]
)
def test_grouped_verdict_and_counter_allowlist(fault):
    first = group(["ERROR", "PASS"])
    data = [first, group(["ERROR"]), group(["PASS"])]
    original = deepcopy(first["verdict"])
    assert outcomes.measure(3, data, original)["singles"] == ["ERROR", "PASS"]
    if fault == "unknown":
        data[2]["counts"][0]["test_path"] = 1
    if fault == "detail":
        data[1]["counts"][0]["addError"] = "message"
    if fault == "extra":
        first["verdict"]["extra"] = 1
    if fault == "count":
        first["counts"].pop()
    if fault == "type":
        first["counts"][0]["stopTest"] = True
    if fault == "verdict":
        first["verdict"]["events"][0] = "FAIL"
    if fault == "group":
        data.pop()
    with pytest.raises((ValueError, Stop)):
        outcomes.measure(3, data, original)


def test_duplicate_never_promoted_even_with_extra_context():
    repeat = group(["DUPLICATE"])
    repeat["counts"][0].update(addError=1, addFailure=1)
    report = outcomes.measure(1, [repeat], repeat["verdict"])
    assert report["events"] == ["DUPLICATE"]
    assert report["controls"] == 2 and report["singles"] == []


@pytest.mark.parametrize("bad", ["order", "name", "evidence", "link"])
def test_first_record_is_flat_and_linked(monkeypatch, bad):
    link = "f" * 64
    report = dict(locations=link, rows=[dict(n=n) for n in (1, 2, 3)])
    records = {}
    for row in report["rows"]:
        for s in ("old", "fixed"):
            n = row["n"]
            r = dict(n=n, side=s, previous=link, source="a" * 64, record=dict(phase="RAN"))
            records[f"{n:02d}-{s}.json"] = r
            link = digest(r)
    report["seal"] = link
    records["upstream.json"] = report
    monkeypatch.setattr(outcomes, "PRIOR", digest(report))
    monkeypatch.setattr(outcomes, "load", lambda _: report)
    monkeypatch.setattr(outcomes.field, "sealed", lambda p: records[p.name])
    assert sorted(outcomes.original()) == [(1, "fixed"), (1, "old"), (3, "fixed"), (3, "old")]
    record = records["02-fixed.json"]
    if bad == "order":
        record["n"] = 1
    if bad == "name":
        record["side"] = "old"
    if bad == "evidence":
        record["record"].update(extra=1)
    if bad == "link":
        record["previous"] = "e" * 64
    with pytest.raises(Stop):
        outcomes.original()
