"""Independent upstream regression suites on exact installed wheels after grading."""

import sys
import tempfile
from pathlib import Path

from cloud.codex.p21 import boxes
from cloud.codex.p21.core import (
    HASH,
    digest,
    directory,
    disconnected,
    exact,
    file,
    load,
    need,
    save,
)

from . import blind, common, custody, distribution, render, series, sources

INPUT = Path("/anonymous")
MARKS = Path("/decisions")


def instructions():
    return digest([common.fingerprint(["compat.py", "compat.sh"]), custody.policy()])


def expected():
    return common.attest("orders", load(common.HERE / "orders.json"))["qualification"][
        "upstream"
    ]


def check_package(name, artifact, base):
    wheel, _, _, _ = artifact
    (candidate,) = wheel.iterdir()
    _, tests, _, _ = sources.check(name)
    # There must be no vendor wheel or source fallback in the pytest process.
    mounts = {
        "/tests": boxes.assemble(base / "tests", tests),
        "/wheels": boxes.assemble(
            base / "wheels", boxes.toolkit(True) | {candidate.name: file(candidate)}
        ),
    }
    result = boxes.single("upstream", sources.TESTS[name], mounts)
    wanted = expected()[name]
    counts = {k: wanted[k] for k in ("passed", "skipped") if wanted[k]}
    if result != dict(exit=0, stats=counts):
        print("SUITE_MISMATCH", name, result["exit"], result["stats"], flush=True)
    exact(result, dict(exit=0, stats=counts), "VENDOR_REGRESSION")
    if name == "more-itertools":
        root = "tests/test_recipes.py::TransposeTests::test_incompatible_"
        for key, kind in (("allow", "skipped"), ("error", "passed")):
            exact(boxes.single("upstream", [root + key], mounts), dict(exit=0, stats={kind: 1}))
    return counts


def submissions(mode, records):
    def entry(p, i):
        return custody.read(records, "participant", p, i)

    if mode == "base":
        for p in range(1, 7):
            yield p, entry(p, 1)["initial"], None
        return
    packet = load(INPUT / "packet", private=True)
    marks = load(MARKS / "signed", private=True)
    results = blind.compare(packet, marks, individual=True)
    for alias, submission in sorted(blind.items(packet).items()):
        p, i = blind.check_body(submission)
        exact(p >= 5, mode == "practice")
        app = entry(p, 1)["initial"].copy()
        if i > 1:
            previous = render.project(entry(p, i - 1)["brief"])
            series.restrict(submission["prior"], series.step(previous))
            app.update(previous["meta"])
            app.update(submission["prior"])
        got = results[alias]
        exact(got["history"], digest(common.hashes(app)))
        brief = render.project(entry(p, i)["brief"])
        series.restrict(submission["delta"], series.step(brief))
        app.update(brief["meta"])
        app.update(submission["delta"])
        exact(got["tree"], digest(common.hashes(app)))
        yield p, app, got["wheel"]


def summarize(mode, entries):
    # Repeat the upstream tests once for each byte-distinct submitted package.
    # Grade and position counts are independent of this deduplication.
    seen = {}
    counts = {}
    catalogue = sources.roster()
    for p, app, expected_wheel in entries:
        name = catalogue[p - 1]
        group = counts.setdefault(name, dict(submissions=0, packages=0, passed=0, skipped=0))
        group["submissions"] += 1
        content = digest(common.hashes({k: v for k, v in app.items() if k.startswith("app/")}))
        if expected_wheel and expected_wheel in seen:
            exact(seen[expected_wheel], content, "WHEEL_COLLISION")
            continue
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            root = Path(tmp)
            artifact = distribution.build(root, app)
            identifier = artifact[2]
            need(identifier not in seen)
            if expected_wheel:
                exact(identifier, expected_wheel, "WRONG_WHEEL")
            stats = check_package(name, artifact, root)
            seen[identifier] = content
        group["packages"] += 1
        group["passed"] += stats["passed"]
        group["skipped"] += stats.get("skipped", 0)
        print("TESTED_WHEEL", len(seen), name, stats["passed"], flush=True)
    return dict(phase=mode, code=instructions(), groups=counts, wheels=digest(seen))


def verified(note, mode):
    data = common.attest("compatibility", note)
    exact(sorted(data), sorted(["phase", "code", "groups", "wheels", "verdict"]))
    exact([data["phase"], data["code"]], [mode, instructions()])
    need(HASH.fullmatch(data["wheels"]))
    if mode == "base":
        exact(data["verdict"], None)
    else:
        need(HASH.fullmatch(data["verdict"]))
    roster = sources.roster()
    projects = {"base": roster, "practice": roster[4:], "study": roster[:4]}[mode]
    exact(sorted(data["groups"]), sorted(projects))
    totals = dict(submissions=0, packages=0, passed=0, skipped=0)
    for pkg, group in data["groups"].items():
        exact(sorted(group), sorted(totals))
        baseline = expected()[pkg]
        need(all(type(v) is int and v >= 0 for v in group.values()))
        need(1 <= group["packages"] <= group["submissions"])
        for k in ("passed", "skipped"):
            exact(group[k], group["packages"] * baseline[k])
        for k in totals:
            totals[k] += group[k]
    exact(
        [totals["submissions"], totals["packages"]],
        {"base": [6, 6], "practice": [12, 4], "study": [74, 21]}[mode],
    )
    return totals


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("base", "practice", "study"))
    need(
        not any(
            Path("/" + p).exists()
            for p in ("book", "hub", "ipc", "vault/responder", "vault/judge", "witness")
        )
    )
    records = custody.pinned()
    directory(common.OUT)
    need(not list(common.OUT.iterdir()), "PRESERVE")
    save(common.OUT / "intent", dict(phase=mode, code=instructions()))
    result = summarize(mode, submissions(mode, records))
    result["verdict"] = None if mode == "base" else digest(load(MARKS / "signed", private=True))
    note = common.attested("compatibility", result)
    counts = verified(note, mode)
    save(common.OUT / "result", note)
    print("UPSTREAM_VERIFIED", mode, counts, digest(note), flush=True)


if __name__ == "__main__":
    common.run(main)
