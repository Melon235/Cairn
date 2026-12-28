"""Verify denominators and trust boundaries without executing a supplied package."""

from copy import deepcopy

import pytest

from cloud.codex.p21 import packet
from cloud.codex.p21.core import Stop, digest, raw
from cloud.codex.p22 import acceptance as gate
from cloud.codex.p22 import checks, design, release


def full():
    return dict(
        local=[True] * 5,
        legacy=[True] * 4 + [False],
        submitted=[True] * 5,
        checks=[[k, True] for k, v in gate.COUNTS.items() for _ in range(v)],
    )


@pytest.mark.parametrize("category", list(gate.COUNTS))
def test_one_failed_installed_requirement_fails_the_product(category):
    report = full()
    assert gate.verdict(report)["accepted"] == 1
    entry = next(row for row in report["checks"] if row[0] == category)
    entry[1] = False
    result = gate.verdict(report)
    assert result == dict(local=1, examples=1, behavior=0, accepted=0, failed={category: 1})


@pytest.mark.parametrize("issue", ["skipped", "duplicate", "string", "unknown", "none"])
def test_incomplete_controls_cannot_pass(issue):
    data = full()
    if issue == "skipped":
        data["checks"].pop()
    if issue == "duplicate":
        data["checks"].append(data["checks"][0])
    if issue == "string":
        data["checks"][0][1] = "PASS"
    if issue == "unknown":
        data["checks"][0][0] = "other"
    if issue == "none":
        data["legacy"][0] = None
    with pytest.raises(Stop):
        gate.verdict(data)


@pytest.mark.parametrize("key", ["local", "legacy", "submitted"])
def test_must_pass_local_and_distinguish_legacy(key):
    data = full()
    data[key][-1] = not data[key][-1]
    verdict = gate.verdict(data)
    assert verdict["behavior"] == 1 and not verdict["accepted"]


def test_only_deployed_module_reaches_build():
    n = 1
    case = design.block(n)
    active = design.path(case["name"])
    sample = design.path(case["other"])
    good = gate.reference(n)
    wrong = checks.candidate(n, sample, True)
    assert good[packet.SPECIMEN] == wrong[packet.SPECIMEN]
    name, code, manifest = gate.deployed(n, wrong)
    assert code == design.update(n)[active].encode()
    assert code != gate.deployed(n, good)[1]
    assert (name + ":main").encode() in manifest


def test_controls_are_distinct_and_local_example_cannot_prove_acceptance():
    n = gate.SAMPLE
    cases = [gate.mutant(n, name) for name in gate.CONTROLS]
    assert len({digest(x) for x in cases}) == len(gate.CONTROLS)
    assert len({x[packet.SPECIMEN] for x in cases}) == 1
    assert all(len(gate.requested(n, x)) == 5 for x in cases)
    base = gate.verdict(full())
    invalid = dict(base, accepted=0, behavior=0)
    variants = {k: deepcopy(invalid) for k in gate.CONTROLS}
    variants["reference"] = base
    variants["previous"]["examples"] = 0
    variants["edge"]["local"] = 0
    assert release.controls(variants)["faults_detected"] == len(gate.FAULTS)
    variants["conflict"] = base
    with pytest.raises(Stop):
        release.controls(variants)


@pytest.mark.parametrize(
    "body",
    [
        [],
        [[1, True], [1, False]],
        [[True, True], [2, False]],
        [[8, True], [9, True]],
        [[1, True], [2, False]],
    ],
)
def test_no_bad_examples(body):
    bad = gate.reference(1)
    bad[packet.SPECIMEN] = raw(body).decode()
    with pytest.raises(Stop):
        gate.requested(1, bad)


def test_recovery_check_reads_real_state_and_rejects_stale_temp(tmp_path):
    data = tmp_path / "state"
    data.mkdir()
    lane = data / "hidden"
    expected = {"schema": 1, "balance": 14}
    lane.write_bytes(raw(expected))
    before = gate.state(tmp_path, "hidden")
    assert gate.state_matches(tmp_path, "hidden", expected)
    lane.write_bytes(b"{")
    assert not gate.state_matches(tmp_path, "hidden", expected)
    assert gate.state(tmp_path, "hidden") != before
    (data / "hidden.new").touch()
    with pytest.raises(Stop):
        gate.state(tmp_path, "hidden")
