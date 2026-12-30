"""Descriptive diagnostics are limited to the already scored failure modes."""

from types import SimpleNamespace

import pytest

from cloud.codex.p21.core import Stop
from cloud.codex.p24 import review as public
from cloud.codex.p24.follow import explain, review


def test_diagnosis_selects_whole_issues_after_scoring():
    trouble = review.record("challenge", public.STRESS, "stress")
    result = {}
    for row in trouble["rows"]:
        if reason := review.failures(row):
            result.setdefault((row["project"], row["case"], reason), []).append(row["scope"])
    assert result == {
        ("1", 4, "OMITTED"): ["limited", "whole"],
        ("3", 2, "DISPLACED"): ["limited", "whole"],
        ("4", 3, "OMITTED"): ["limited", "whole"],
    }


def test_failure_modes_ignore_single_misses_and_unrelated_first_changes():
    sample = {
        "plain": {"rank": 0},
        "example": {"rank": 3},
        "noise": {"rank": 0},
        "mislabeled": {"decoy": True},
    }
    assert review.failures(sample) is None
    sample["example"]["rank"] = 0
    assert review.failures(sample) == "OMITTED"
    sample["plain"]["rank"] = 1
    assert review.failures(sample) == "DISPLACED"
    sample["mislabeled"]["decoy"] = False
    assert review.failures(sample) is None


def test_source_is_never_emitted_or_evaluated():
    sample = "Reproducer\n```python\nfrom demo import read\nobj.x = read('fixture')\na, b = read()\nraise AssertionError()\n```"
    value = explain.shape(sample)
    assert value["direct"] == 1 and value["calls"] == 3
    assert value["non_simple_assignment"] == 2 and value["unpack"] == 1
    assert value["other_statements"] == 1
    text = public.sanitized(value)
    for s in (b"demo", b"fixture", b"AssertionError", b"read"):
        assert s not in text
    assert explain.shape("Plain request") is None


def test_position_is_one_based_and_rejects_duplicate_evidence():
    def lead(k):
        return SimpleNamespace(record=SimpleNamespace(memory_id=k))

    leads = [lead(k) for k in ("one", "two", "three")]
    assert explain.position(leads, "two") == 2
    assert explain.position(leads[:1], "two") == 0
    with pytest.raises(Stop):
        explain.position(leads + leads, "two")
    assert explain.identify(None, "two", "three") == "NONE"
    actual = [explain.identify(SimpleNamespace(lead=x), "two", "three") for x in leads]
    assert actual == ["OTHER", "TARGET", "DISTRACTOR"]
