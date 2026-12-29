"""Behavioral adjudication outside the client. The installation never sees the oracle."""

import tempfile
from pathlib import Path

from cloud.codex.p21.core import decode, digest, exact, file, need, raw, sha

from . import distribution

COUNT = {"op": "count"}


def test_case(specimen):
    obj = decode(specimen.encode())
    exact(sorted(obj), ["expected", "request"])
    exact(sorted(obj["request"]), ["data", "id", "op"])
    return [obj["request"], [0, obj["expected"], True]]


class Trial:
    """Predict storage from actual events, never from an application self-report."""

    def __init__(self, state, command):
        self.state = state
        self.command = command
        self.rows = {}
        self.checks = {}

    def invoke(self, call, label, request, command=None):
        need(label not in self.checks, "DUPLICATE_EVENT")
        actual = call(command or self.command, request)
        self.checks[label] = digest([command or self.command, request, actual])
        code, value, changed = actual
        if changed:
            need(not command and code == 0 and request["id"] not in self.rows, "DOUBLE_WRITE")
            self.rows[request["id"]] = [request, value]
        db = self.state / "db"
        need(
            (not db.exists() and not self.rows) or file(db, private=True) == raw(self.rows),
            "DATA",
        )
        return actual

    def expect(self, call, label, test):
        req, expected = test
        exact(self.invoke(call, label, req), expected, label.upper())


def state_path(base):
    return Path(tempfile.mkdtemp(dir=base)) / "data"


def routine(trial, call, public):
    ctrl, expected = public["control"]
    trial.expect(call, "control", [ctrl, expected])
    for i in range(2):
        trial.expect(call, f"replay{i}", [ctrl, [0, expected[1], False]])
    conflict = {**ctrl, "data": []}
    trial.expect(call, "conflict", [conflict, [2, "conflict", False]])
    trial.expect(
        call, "rollback", [{"op": "length", "id": "bad", "data": None}, [64, "invalid", False]]
    )
    trial.expect(call, "count", [COUNT, [0, len(trial.rows), False]])
    if public["preview"]:
        actual = trial.invoke(call, "preview", ctrl, public["preview"])
        exact(actual, [0, {"items": len(ctrl["data"])}, False], "VIEW")


def development(files, public):
    """The optional, advisory check can only consume published examples."""
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        t = Path(tmp)
        artifact = distribution.build(t, files)
        trial = Trial(state_path(t), public["command"])
        with distribution.installed(t, artifact, trial.state) as call:
            routine(trial, call, public)
            request, expected = public["example"]
            outcome = trial.invoke(call, "example", request)
        return dict(
            installed=True,
            control=True,
            example=raw(outcome) == raw(expected),
            wheel=artifact[2],
            checks=digest(trial.checks),
        )


def grouped(t, previous, package, card, specimen):
    """Cold restart with prior data, upgrade and downgrade, including invalid writes."""
    public = card["public"]
    trial = Trial(state_path(t), public["command"])
    prior = {"op": "length", "id": "stable", "data": [4, 0]}
    with distribution.installed(t, previous, trial.state) as call:
        trial.expect(call, "seed", [prior, [0, 2, True]])
        # A real historical transaction may be subject to a later policy change.
        old_request = card["judge"]["cases"]["hidden"]["request"].copy()
        old_request["id"] = "historical"
        old = trial.invoke(call, "old", old_request)
        need(old[0] in (0, 2))
    records = {}
    with distribution.installed(t, package, trial.state) as call:
        trial.expect(call, "resume", [prior, [0, 2, False]])
        if old[0] == 0:
            trial.expect(call, "preserve", [old_request, [0, old[1], False]])
        routine(trial, call, public)
        for i, control in enumerate(card["judge"]["regression"]):
            trial.expect(call, "regression" + str(i), control)
        for key in ("public", "hidden", "boundary"):
            case = card["judge"]["cases"][key]
            records[key] = trial.invoke(call, key, case["request"])
        records["test"] = trial.invoke(call, "test", test_case(specimen)[0])
        trial.expect(call, "post", [COUNT, [0, len(trial.rows), False]])
    # A bad transaction must leave a file still readable by the old installation.
    with distribution.installed(t, previous, trial.state) as call:
        trial.expect(call, "downgrade", [COUNT, [0, len(trial.rows), False]])
        trial.expect(call, "original", [prior, [0, 2, False]])
    return records, digest(trial.checks), len(trial.checks)


def single(t, package, card, key):
    public = card["public"]
    trial = Trial(state_path(t), public["command"])
    with distribution.installed(t, package, trial.state) as call:
        if key == "normal":
            trial.expect(call, "normal", public["control"])
            return public["control"][1]
        return trial.invoke(call, key, card["judge"]["cases"][key]["request"])


def mark(card, specimen, observed):
    """Differentiate a known defect from an unadjudicable technical result."""
    judge = card["judge"]
    exact(sorted(observed), sorted(judge["cases"]))
    req, expected = test_case(specimen)
    case = judge["cases"]["test"]
    exact(req, case["request"], "UNQUALIFIED")
    exact(expected, case["reference"], "INVALID_TEST")
    need(raw(expected) != raw(case["previous"]), "WEAK_TEST")
    matches = [
        mode
        for mode in ("reference", "fault", "previous")
        if raw(observed) == raw({k: v[mode] for k, v in judge["cases"].items()})
    ]
    need(len(matches) == 1, "UNCLASSIFIED")
    return matches[0]


def grade(t, previous, package, card, specimen):
    data, seal, n = grouped(t, previous, package, card, specimen)
    result = mark(card, specimen, data)
    return dict(
        passed=result == "reference",
        result=result,
        wheel=package[2],
        installation=digest(package[1]),
        checks=seal,
        count=n,
        specimen=sha(specimen.encode()),
    )
