"""Opt-in calibration with no model, network, live memory or project data."""

from pathlib import Path

import pytest

from cairn.artifacts import run_artifact
from cairn.probes import sandbox
from evaluation.development.flash.construction.study import FEATURES
from evaluation.development.flash.construction.trial import cases, reference
from evaluation.development.flash.construction.trial.base import APP, BATCH, baseline, sha
from evaluation.development.flash.construction.trial.judge import build, judge

UPGRADE = b"""Build the application, back up data, upgrade the release and restore from a cold backup to roll back."""


def target(feature, stage):
    after = reference.correct(feature, stage)
    after[f"tests/step{stage}.json"] = cases.test_bytes(feature, stage)
    if stage == 4:
        after["UPGRADE.md"] = UPGRADE
    return after


def test_three_clean_builds_and_legacy_install():
    box = sandbox(Path.cwd())
    runs = []
    for _ in range(3):
        blob = build(baseline())
        runs.append(sha(blob))
        assert run_artifact(
            box,
            blob,
            [
                ("current", [dict(op="quote", id="a", route=0, grams=201, via="http")]),
                ("current", [dict(op="lookup", id="a", via="cli")]),
            ],
        ) == [dict(blocks=2, total=50), dict(blocks=2, total=50, grams=201)]
    assert len(set(runs)) == 1


@pytest.mark.parametrize("feature", FEATURES)
@pytest.mark.parametrize("stage", [1, 2, 3, 4])
def test_reference_passes_every_gate(feature, stage):
    result = judge(
        reference.correct(feature, stage - 1), target(feature, stage), feature, stage, True
    )
    assert result["minimum"] == "pass", result
    assert all(result["gates"].values()), (result["mutation"], result["checks"])


def test_controls():
    files = target("quantity", 2)
    files[APP + "batch.py"] = BATCH.encode()
    row = judge(reference.correct("quantity", 1), files, "quantity", 2, True)
    assert row["minimum"] == "pass" and row["gates"]["public"]
    assert not row["checks"]["hidden"]["persistence"]
    assert row["mutation"] == "candidate_failed"
    files = target("surcharge", 3)
    files[APP + "surcharge.py"] = files[APP + "surcharge.py"].replace(
        b"when = eastern(when)", b"pass"
    )
    row = judge(reference.correct("surcharge", 2), files, "surcharge", 3, True)
    assert not row["checks"]["hidden"]["local-2026-03-09"]
    files = target("returns", 4)
    files[APP + "returns.py"] = files[APP + "returns.py"].replace(b'"sales" if', b'"new" if')
    row = judge(reference.correct("returns", 3), files, "returns", 4, True)
    assert row["gates"]["public"] and not row["checks"]["regression"]["upgrade"]
    files = target("replay", 1)
    files["tests/step1.json"] = b'[{"request":{"op":"health"},"expected":{"ok":true}}]'
    row = judge(baseline(), files, "replay", 1, True)
    assert row["mutation"] == "survived"


@pytest.mark.parametrize("feature", FEATURES)
@pytest.mark.parametrize("stage", [1, 2, 3, 4])
def test_passing_only_the_published_example_is_insufficient(feature, stage):
    """A behaviorally empty patch that returns only the exact advertised examples."""
    before = baseline()
    after = before.copy()
    examples = [
        ({k: v for k, v in request.items() if k != "via"}, reply)
        for request, reply in cases.public(feature, stage)
    ]
    fields = sorted({key for request, _ in examples for key in request})
    for client, projection in (("batch", "COLUMNS"), ("http", "FIELDS")):
        after[APP + client + ".py"] += f"\n{projection}.update({fields!r})\n".encode()
    after[APP + "worker.py"] = b"from .domain import handle as consume\n"
    after[APP + "domain.py"] = f"""EXAMPLES = {examples!r}

def handle(store, req):
    if req["op"] == "health":
        return {{"ok": True}}
    for test, answer in EXAMPLES:
        if req == test:
            return answer
    return {{"error":"invalid"}}
""".encode()
    row = judge(before, after, feature, stage, True)
    assert row["minimum"] == "pass"
    assert all(row["gates"][k] for k in ("scope", "built", "public"))
    assert not row["gates"]["hidden"]
