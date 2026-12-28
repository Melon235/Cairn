"""Checks for the additional grouped-versus-isolated upstream test gate."""

import copy

import pytest

from cloud.codex.p21.core import Stop
from cloud.codex.p22 import labels


def observed(event):
    kind = {"PASS": "addSuccess", "ERROR": "addError", "FAIL": "addFailure"}[event]
    return dict(
        verdict=dict(events=[event], exit=int(event != "PASS"), extra=0),
        counts=[dict(startTest=1, stopTest=1, **{kind: 1})],
    )


@pytest.mark.parametrize("event", ["PASS", "FAIL", "ERROR"])
def test_single_event_must_be_unique_consistent_and_expected(event):
    item = observed(event)
    assert all(labels.single(item, event, event != "PASS").values())
    assert not labels.single(item, event, event == "PASS")["expected"]
    different = "ERROR" if event != "ERROR" else "FAIL"
    assert not labels.single(item, different, event != "PASS")["consistent"]


@pytest.mark.parametrize(
    "mutation", ["missing", "twice", "skipped", "sub", "repeat", "extra", "exit", "two"]
)
def test_incomplete_or_mixed_single_never_passes(mutation):
    item = observed("PASS")
    counts = item["counts"][0]
    v = item["verdict"]
    if mutation == "missing":
        del counts["stopTest"]
    if mutation == "twice":
        counts["startTest"] = 2
    if mutation == "skipped":
        counts["addSkip"] = 1
    if mutation == "sub":
        counts["subError"] = 2
    if mutation == "repeat":
        counts["addSuccess"] = 2
    if mutation == "extra":
        v["extra"] = 1
    if mutation == "exit":
        v["exit"] = 1
    if mutation == "two":
        counts["addFailure"] = 1
    assert not all(labels.single(item, "PASS", False).values())


@pytest.mark.parametrize("event", ["SKIP", "UNEXPECTED", "MISSING", "DUPLICATE", "DEPENDENCY"])
def test_technical_event_or_expected_failure_cannot_certify_a_defect(event):
    item = observed("FAIL")
    item["verdict"]["events"] = [event]
    assert not labels.single(item, event, True)["expected"]
    assert not labels.single(item, event, True)["isolated"]


def test_multiple_subtests_with_one_method_are_not_duplicate_dispatches():
    item = observed("FAIL")
    item["counts"] = [dict(startTest=1, stopTest=1, subSuccess=26, subError=4)]
    assert all(labels.single(item, "FAIL", True).values())
    item["counts"][0]["addFailure"] = 1
    assert not labels.single(item, "FAIL", True)["isolated"]


def fixture():
    previous = labels.source("G")["rows"][0]
    pair = copy.deepcopy(previous["pair"])
    singles = {s: [observed(v) for v in pair[s]["events"]] for s in labels.judge.SIDES}
    return dict(n=1, tag="G", pair=pair, singles=singles), previous


@pytest.mark.parametrize("issue", ["event", "control", "exit", "omission", "duplicate"])
def test_grouped_pass_alone_cannot_admit_a_case(issue):
    row, previous = fixture()
    assert labels.check(row, previous, "G")["qualifies"]
    if issue == "event":
        row["singles"]["old"][0] = observed("PASS")
    if issue == "control":
        row["singles"]["fixed"][-1] = observed("ERROR")
    if issue == "exit":
        row["singles"]["old"][0]["verdict"]["exit"] = 0
    if issue == "omission":
        row["singles"]["fixed"][0]["counts"] = [{}]
    if issue == "duplicate":
        row["singles"]["old"][0]["counts"][0]["startTest"] = 2
    result = labels.check(row, previous, "G")
    assert result["original"] == "VERIFIED" and result["runs"] == 6
    assert not result["qualifies"] and result["accepted"] == 5


@pytest.mark.parametrize(
    "issue", ["count", "case", "tag", "order", "side", "wheel", "boolean", "unknown"]
)
def test_pair_integrity_precedes_individual_results(issue):
    row, previous = fixture()
    if issue == "count":
        row["singles"]["fixed"].pop()
    if issue == "case":
        row["n"] = True
    if issue == "tag":
        row["tag"] = "M"
    if issue == "order":
        row["pair"]["old"]["events"].reverse()
    if issue == "side":
        del row["singles"]["old"]
    if issue == "wheel":
        row["pair"]["old"]["wheel"] = "0" * 64
    if issue == "boolean":
        row["singles"]["fixed"][0]["counts"][0]["startTest"] = True
    if issue == "unknown":
        row["singles"]["fixed"][0]["counts"][0]["other"] = 1
    with pytest.raises(ValueError):
        labels.check(row, previous, "G")


def test_current_gate_never_pools_or_replaces_original_cases():
    assert list(labels.PUBLISHED) == list(labels.SIZES) == ["E", "G", "M"]
    assert [sum(v[i] for v in labels.SIZES.values()) for i in range(3)] == [19, 27, 38]
    assert [
        sum(r["outcome"] == "VERIFIED" for r in labels.source(tag)["rows"])
        for tag in labels.PUBLISHED
    ] == [10, 3, 4]
    with pytest.raises(Stop):
        labels.reviewed(dict(version="0" * 64, seal="0" * 64, rows=[], results={}))
