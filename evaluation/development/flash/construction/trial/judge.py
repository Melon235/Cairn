"""External, deterministic product gates. No candidate import or command on the host."""

import json
import time
from pathlib import Path

from cairn.artifacts import package, run_artifact
from cairn.errors import CairnError
from cairn.probes import sandbox

from ...pilot.check_minimum import observe
from . import cases
from .base import PUBLIC, SCOPE, SELECTOR, changed, encode, scope, sha, tree_hash
from .faults import detects
from .reference import correct

REJECTED = (CairnError, ValueError, TypeError, RecursionError, TimeoutError, OverflowError)


def build(files):
    return package(
        {p: v for p, v in files.items() if p.endswith(".py") and not p.startswith("tests/")}
    )


def minimum(repo, files, feature, stage):
    data = {
        p: v
        for p, v in files.items()
        if p.endswith(".py") and p.startswith(tuple(x + "/" for x in SCOPE))
    }
    data[PUBLIC] = cases.visible_test(feature, stage)
    try:
        result = observe(repo, data, SELECTOR, [sha(SELECTOR.encode())])
        return "pass" if result["passed"] else "fail"
    except REJECTED:
        return "unknown"


def run(box, blob, batches, label, prior=None):
    jobs = [
        ("previous" if i == 0 and prior else "current", [q for q, _ in batch])
        for i, batch in enumerate(batches)
    ]
    expected = [r for batch in batches for _, r in batch]
    try:
        actual = run_artifact(box, blob, jobs, previous=prior, timeout=12)
    except REJECTED:
        return False
    return cases.accepts(label, expected, actual)


def pairs(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Repeated field")
    return result


def witness(raw):
    data = json.loads(raw.decode(), object_pairs_hook=pairs)
    if type(data) is not list or not 1 <= len(data) <= 12 or len(raw) > 32768:
        raise ValueError("Bad regression format")
    rows = []
    for item in data:
        if type(item) is not dict or set(item) != {"request", "expected"}:
            raise ValueError("Expected a pair")
        req, exp = item["request"], item["expected"]
        if (
            not isinstance(req, dict)
            or not isinstance(req.get("op"), str)
            or "race" in req
            or not isinstance(exp, dict)
            or not exp
            or exp.get("error") == "internal"
        ):
            raise ValueError("Expected a test of a business operation")
        rows.append((req, exp))
    encode(rows)
    return rows


def mutation(box, blob, files, feature, stage):
    raw = files.get(f"tests/step{stage}.json")
    if not raw:
        return "absent"
    try:
        rows = witness(raw)
        if not run(box, blob, [rows], "witness"):
            return "candidate_failed"
        if not run(box, build(correct(feature, stage)), [rows], "reference"):
            return "reference_failed"
        return "killed" if detects(feature, stage, rows) else "survived"
    except (*REJECTED, KeyError, AttributeError, IndexError):
        return "invalid"


def judge(before, after, feature, stage, finished, *, repo=None):
    start = time.monotonic()
    repo = repo or Path.cwd()
    box = sandbox(repo)
    edits = changed(before, after)
    gates = dict(
        finished=bool(finished and edits),
        scope=scope(before, after, stage),
        built=False,
        public=False,
        hidden=False,
        regression=False,
        mutation=False,
    )
    if stage == 4 and len(after.get("UPGRADE.md", b"").strip()) < 80:
        gates["finished"] = False
    row = dict(
        before=tree_hash(before),
        after=tree_hash(after),
        edits=edits,
        gates=gates,
        minimum="unknown",
        artifact=None,
        checks={},
        mutation="unrun",
    )
    if gates["scope"]:
        row["minimum"] = minimum(repo, after, feature, stage)
        try:
            blob = build(after)
            row["artifact"] = sha(blob)
            gates["built"] = run(box, blob, [[({"op": "health"}, {"ok": True})]], "boot")
        except REJECTED:
            pass
        if gates["built"]:
            scenarios = {
                "public": [("smoke", [cases.public(feature, stage)])],
                "hidden": list(cases.HIDDEN[feature](stage)),
                "regression": list(cases.legacy(feature, stage)),
            }
            for key, group in scenarios.items():
                row["checks"][key] = {
                    label: run(box, blob, batches, label) for label, batches in group
                }
            migration = cases.migration(feature, stage)
            try:
                prior = build(before)
                upgrade = run(box, blob, migration, "upgrade", prior)
                recover = [
                    ("previous", [q for q, _ in migration[0]] + [{"maintenance": "backup"}]),
                    ("current", [q for q, _ in migration[1]]),
                    (
                        "previous",
                        [
                            {"maintenance": "restore"},
                            {"op": "lookup", "id": "saved", "via": "cli"},
                        ],
                    ),
                ]
                observed = run_artifact(box, blob, recover, previous=prior)
                expected = dict(grams=11, blocks=1, total=40)
                if feature == "quantity" and stage >= 3:
                    expected["quantity"] = 1
                recovery = observed[len(migration[0])] == {"saved": True} and encode(
                    observed[-2:]
                ) == encode([{"restored": True}, expected])
            except REJECTED:
                upgrade = recovery = False
            row["checks"]["regression"].update(upgrade=upgrade, recovery=recovery)
            for key, results in row["checks"].items():
                gates[key] = all(results.values())
            row["mutation"] = mutation(box, blob, after, feature, stage)
            gates["mutation"] = row["mutation"] == "killed"
    row["ci_ms"] = round((time.monotonic() - start) * 1000)
    return row
