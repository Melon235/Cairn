"""The closed trial can be recounted from packaged, redacted evidence alone."""

import json
from collections import Counter

import pytest

from evaluation.development.flash.multifile import analysis, run, tally
from evaluation.development.flash.multifile.request_account import CAP, final_bill


def raw():
    return [
        json.loads(line) for line in (tally.DEST / "sessions.jsonl").read_bytes().splitlines()
    ]


def test_full_evidence_and_sensitivities():
    stats = tally.recount()
    items = raw()
    bill = stats["billing"]
    assert 113 <= bill["starts"] == len(items) <= 119
    assert bill["completed"] == 108
    assert bill["retried"] == bill["lost"]
    assert len(set(bill["lost"])) == len(items) - 108
    assert bill["unknown_cap_nusd"] == CAP * len(bill["lost"])
    assert bill["upper_nusd"] == bill["known_peak_nusd"] + bill["unknown_cap_nusd"]
    assert bill["peak_held_nusd"] <= 10_000_000_000
    assert not stats["gates"]["B"]["Q03"]
    assert not stats["protocol_review"]["full_same_version"]
    assert items[21]["slot"] == "M08-G" and items[21]["stop"]
    assert not items[21]["assessment"]["final"]["strict"]
    assert items[21]["assessment"]["memory"] != items[22]["assessment"]["memory"]
    assert items[21]["assessment"]["head"] == items[22]["assessment"]["head"]
    for arm, group in stats["overall"].items():
        batch = [r for r in items if r["planned"].endswith(arm)]
        settled = [r for r in batch if r["accounted"]]
        first = [r for r in batch if r["slot"] == r["planned"]]
        assert group["n"] == len(settled) == len(first) == 36
        assert group["total_ms"] == sum(r["elapsed_ms"] for r in batch)
        assert group["strict"] == sum(r["assessment"]["final"]["strict"] for r in settled)
        assert (
            group["p95_ms"]
            == sorted(
                sum(x["elapsed_ms"] for x in batch if x["planned"] == r["planned"])
                for r in first
            )[34]
        )
        assert stats["sensitivity"]["first_attempt"][arm]["strict"] == sum(
            r["accounted"] and r["assessment"]["final"]["strict"] for r in first
        )
        assert stats["protocol_review"]["same_version"]["groups"][arm]["n"] == 35
        affected = {key.split("-")[0] for key in bill["lost"]} | {"M08"}
        assert stats["sensitivity"]["no_transport_or_split"]["groups"][arm]["n"] == 36 - len(
            affected
        )
    assert Counter(r["planned"] for r in items).most_common(1)[0][1] == 2
    assert not {k for r in items for k in r} & {"prompt", "credential", "changes", "draft"}


def test_closed_launch_and_no_mutation_of_attempts(tmp_path):
    with pytest.raises(PermissionError, match="closed"):
        run.authorize(tmp_path)
    items = raw()
    evidence = json.loads((tally.DEST / "review.json").read_bytes())
    before = json.dumps(items)
    reviewed, _ = tally.adjudicate(items, evidence)
    assert len(reviewed) == 108 and before == json.dumps(items)
    for r, source in zip(reviewed, (i for i in items if i["accounted"]), strict=True):
        for field in ("final", "raw", "reference", "head", "elapsed_ms"):
            assert r["assessment"][field] == source["assessment"][field]
    with pytest.raises(ValueError):
        analysis.rows(items)
    for field in ("meter", "previous_nusd", "open"):
        altered = raw()
        altered[65][field] = dict(meter=[], previous_nusd=0, open=True)[field]
        with pytest.raises(ValueError):
            final_bill(altered)
    evidence["rejected"]["M08-G"]["events"][-2]["ok"] = True
    with pytest.raises(ValueError):
        tally.adjudicate(items, evidence)
