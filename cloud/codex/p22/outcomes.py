"""Diagnose the two E anomalies without regrading them or exposing test names."""

import sys
import tempfile
from pathlib import Path

from cloud.codex.p20.blind import acquire, judge, oracle, packet
from cloud.codex.p21.core import digest, directory, disconnected, exact, file, load, need, sha

from . import field, lab, materials, selection, upstream

PRIOR = "ad01b6121062d83efa2740518e680ba0595ce79ca10a24539fb4b827e418ef4d"
EVENTS = {
    "startTest",
    "stopTest",
    "addSuccess",
    "addFailure",
    "addError",
    "addSkip",
    "subSuccess",
    "subError",
    "addExpectedFailure",
    "addUnexpectedSuccess",
}
STUDY = (1, 3)
REPORT = "events.json"


def identity():
    return digest(
        [
            upstream.grader(),
            {
                k: sha(file(lab.HERE / k))
                for k in ("event_runner.py", "outcomes.py", "outcomes.sh")
            },
        ]
    )


def validate(observed, count):
    exact(sorted(observed), ["counts", "verdict"])
    oracle.validate(observed["verdict"], count)
    exact(len(observed["counts"]), count)
    for item in observed["counts"]:
        need(type(item) is dict and set(item) <= EVENTS)
        need(all(type(v) is int and 0 < v <= 10000 for v in item.values()))


def original():
    published = load(lab.HERE / "upstream.json")
    exact(digest(published), PRIOR)
    exact(field.sealed(Path("/audit/upstream.json")), published)
    link = published["locations"]
    matches = {}
    for row in published["rows"]:
        n = row["n"]
        for s in judge.SIDES:
            received = field.sealed(Path(f"/audit/{n:02}-{s}.json"))
            exact([received["previous"], received["n"], received["side"]], [link, n, s])
            if n in STUDY:
                matches[n, s] = received
            link = digest(received)
    exact(link, published["seal"])
    return matches


def exercise(root, case, expected, fixed):
    archive = upstream.ARCHIVES / (case["base"] + ".tar.gz")
    exact(acquire.checksum(archive), expected["source"])
    tree = root / "source"
    upstream.unpack(archive, case["base"], tree)
    oracle.apply(tree, case["checks"])
    tests = root / "tests"
    (tree / "tests").rename(tests)
    previous = expected["record"]
    exact(sha(packet.encode(oracle.snapshot(tests))), previous["tests"])
    files = (
        oracle.apply(tree, case["solution"], target=case["target"])
        if fixed
        else oracle.snapshot(tree)
    )
    out = root / "dist"
    out.mkdir()
    exact(oracle.launch("build", {"/source": tree, "/out": out}), {"built": True})
    exact(oracle.wheel(out, files), previous["wheel"])
    names = oracle.labels(case)
    count = len(case["failed"])
    runs = [names]
    if count > 1:
        runs.extend([[name, *names[count:]] for name in names[:count]])
    results = []
    for i, labels in enumerate(runs):
        schedule = root / f"select-{i}.json"
        target = case["target"]
        packet.save(
            schedule, packet.encode(dict(labels=labels, target=target, sha=files[target]))
        )
        observed = oracle.launch(
            "test",
            {
                "/artifact": out,
                "/tests": tests,
                "/spec": schedule,
                "/runner.py": lab.HERE / "event_runner.py",
                "/original.py": oracle.HERE / "runner.py",
            },
        )
        validate(observed, len(labels))
        results.append(observed)
    return results


def measure(n, group, previous):
    size = 1 if n == 1 else 2
    exact(len(group), 1 if n == 1 else 3)
    whole = group[0]
    validate(whole, size + 2)
    exact(whole["verdict"], {k: previous[k] for k in ("events", "exit", "extra")})
    for single in group[1:]:
        validate(single, 3)
    return dict(
        events=whole["verdict"]["events"][:size],
        counts=whole["counts"][:size],
        singles=[v["verdict"]["events"][0] for v in group[1:]],
        controls=sum(v["verdict"]["events"][-2:].count("PASS") for v in group),
        extras=sum(v["verdict"]["extra"] for v in group),
    )


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("grade", "audit", "rebuild"))
    directory(upstream.GRADED)
    exact(acquire.checksum(materials.PIN), materials.PIN_SHA)
    locks = load(materials.PIN)
    evidence = original()
    cases = selection.locked(acquire.BASE)
    code = identity()
    link = digest([PRIOR, code])
    rows = []
    names = [REPORT]
    for n in STUDY:
        case = cases[n - 1]
        exact(len(case["controls"]), 2)
        pair = {}
        for side in judge.SIDES:
            name = f"{n:02d}-{side}.json"
            names.append(name)
            path = upstream.GRADED / name
            match = evidence[n, side]
            exact(locks[case["base"]], match["source"])
            meta = dict(n=n, side=side, previous=link)
            if (mode == "grade" and not path.exists()) or mode == "rebuild":
                with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
                    data = exercise(Path(tmp), case, match, side == "fixed")
                exact(identity(), code)
                if mode == "grade":
                    field.commit(path, dict(meta, observations=data))
                else:
                    exact(field.sealed(path), dict(meta, observations=data))
            record = field.sealed(path)
            exact(record, dict(meta, observations=record["observations"]))
            pair[side] = measure(n, record["observations"], match["record"])
            link = digest(record)
            if mode != "audit":
                print("RECOUNTED", n, side, flush=True)
        rows.append(dict(n=n, **pair))
    result = dict(version=code, original=PRIOR, seal=link, rows=rows)
    upstream.compare(REPORT, result, mode == "grade")
    exact(sorted(p.name for p in upstream.GRADED.iterdir()), sorted(names))
    print("EVENTS", digest(result), flush=True)


if __name__ == "__main__":
    lab.isolated(main)
