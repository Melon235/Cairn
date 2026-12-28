"""Additional gate for engineering labels. Preserve every original result and the full set."""

import sys
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from cloud.codex.p20.blind import acquire, judge, oracle, packet
from cloud.codex.p21.core import (
    HASH,
    digest,
    directory,
    disconnected,
    exact,
    file,
    load,
    need,
    sha,
)

from . import (
    field,
    lab,
    materials,
    outcomes,
    paired,
    remaining,
    reservoir,
    sample,
    selection,
    upstream,
)

PUBLISHED = {
    "E": ("upstream.json", "ad01b6121062d83efa2740518e680ba0595ce79ca10a24539fb4b827e418ef4d"),
    "G": ("paired.json", "d8a4003385d7a0855945bb5d2ac55ece83d44a906ecf0f475f4aca4ee16c802b"),
    "M": (
        "remaining-paired.json",
        "122f9f28c7b39e99ef5218b0970e6e8453232299ed789b13ba9012bc8a53758f",
    ),
}
SIZES = {"E": (12, 15, 24), "G": (3, 6, 6), "M": (4, 6, 8)}
REPORT = "labels.json"


def identity():
    return digest(
        [
            PUBLISHED,
            paired.identity(),
            outcomes.identity(),
            {
                n: sha(file(lab.HERE / n))
                for n in (
                    "labels.py",
                    "labels.sh",
                    "reservoir.py",
                    "sample.py",
                    "remaining.py",
                    "selection.py",
                    "materials.py",
                    "field.py",
                )
            },
        ]
    )


def source(tag):
    name, expected = PUBLISHED[tag]
    exact(sha(file(lab.HERE / name)), expected)
    return load(lab.HERE / name)


def single(observation, grouped, negative):
    """One invocation, one method. A method may contain several subtests."""
    need(type(negative) is bool and grouped in oracle.EVENTS)
    outcomes.validate(observation, 1)
    data = observation["verdict"]
    (event,) = data["events"]
    callbacks = Counter(observation["counts"][0])
    ordinary = sum(value for key, value in callbacks.items() if key.startswith("add"))
    ended = callbacks["startTest"] == callbacks["stopTest"] == 1
    if event == "PASS":
        unique = ordinary == callbacks["addSuccess"] == 1 and not callbacks["subError"]
    elif event in ("FAIL", "ERROR"):
        method = "addFailure" if event == "FAIL" else "addError"
        unique = (ordinary == callbacks[method] == 1 and not callbacks["subError"]) or (
            not ordinary and callbacks["subError"] > 0
        )
    else:
        unique = False
    return dict(
        consistent=event == grouped,
        isolated=bool(ended and unique and not data["extra"]),
        expected=event in (("FAIL", "ERROR") if negative else ("PASS",))
        and data["exit"] == int(negative),
    )


def check(row, previous, tag):
    exact(sorted(row), sorted(["tag", "n", "pair", "singles"]))
    exact([row["tag"], row["n"]], [tag, previous["n"]])
    size = previous["defects"]
    case = dict(failed=range(size), controls=range(2))
    exact(previous["controls"], 2)
    pair = row["pair"]
    if tag == "E":
        exact(judge.summary(SimpleNamespace(ordinal=row["n"], case=case), pair), previous)
    else:
        exact(pair, previous["pair"])
        exact(judge.verify(pair, case), previous["outcome"])
    exact(sorted(row["singles"]), sorted(judge.SIDES))
    counts = Counter()
    for side in judge.SIDES:
        group = pair[side]
        exact(group["phase"], "RAN")
        for i, (event, item) in enumerate(
            zip(group["events"], row["singles"][side], strict=True)
        ):
            verdict = single(item, event, side == "old" and i < size)
            counts["runs"] += 1
            counts["agreements"] += int(verdict["consistent"])
            counts["clean"] += int(verdict["isolated"])
            counts["expected"] += int(verdict["expected"])
            counts["accepted"] += int(all(verdict.values()))
            counts["controls"] += int(i >= size and all(verdict.values()))
    need(counts["runs"] == (size + 2) * 2)
    return dict(
        n=row["n"],
        original=previous["outcome"],
        qualifies=(previous["outcome"] == "VERIFIED" and counts["runs"] == counts["accepted"]),
        **counts,
    )


def summarize(rows):
    scores = {}
    start = 0
    for tag, (n, d, c) in SIZES.items():
        original = source(tag)["rows"]
        exact([v["n"] for v in original], list(range(1, n + 1)))
        exact([sum(v[k] for v in original) for k in ("defects", "controls")], [d, c])
        cases = [
            check(row, old, tag)
            for row, old in zip(rows[start : start + n], original, strict=True)
        ]
        start += n
        tally = {
            key: sum(r[key] for r in cases)
            for key in (
                "runs",
                "agreements",
                "clean",
                "expected",
                "accepted",
                "controls",
                "qualifies",
            )
        }
        exact(tally["runs"], (d + c) * 2)
        scores[tag] = dict(cases=cases, totals=tally)
    exact(len(rows), start)
    return scores


def reviewed(report):
    exact(sorted(report), sorted(["version", "seal", "rows", "results"]))
    exact(report["version"], identity())
    need(HASH.fullmatch(report["seal"]))
    results = summarize(report["rows"])
    link = report["version"]
    for row in report["rows"]:
        for side in judge.SIDES:
            link = digest(
                dict(
                    tag=row["tag"],
                    n=row["n"],
                    side=side,
                    group=digest(row["pair"][side]),
                    previous=link,
                    observations=row["singles"][side],
                )
            )
    exact(link, report["seal"])
    exact(report["results"], results)
    return results


def cohorts():
    # Keep the temporary DuckDB import and the snapshot of the shard unique.
    previous, pool, unused = selection.candidates(acquire.BASE, partitions=True)
    initial = selection.select(pool)
    disjoint = sample.sample(unused)
    final, known = remaining.choose(pool, previous + initial + disjoint)
    exact(known, remaining.FAMILIAR)
    groups = dict(E=initial, G=disjoint, M=final)
    for tag, module in (("E", selection), ("G", sample), ("M", remaining)):
        rows = groups[tag]
        exact(sample.commitment(rows), module.PLAN)
        if tag != "E":
            exact(len(rows), module.COUNT)
            exact([r["project"] for r in rows], module.projects())
            exact(Counter(r["project"] for r in rows), module.PROJECTS)
        n, d, c = SIZES[tag]
        exact(
            [sum(len(r.get(k, ())) for r in rows[:n]) for k in ("failed", "controls")], [d, c]
        )
        need(all((r["project"] == selection.DJ) == (i < n) for i, r in enumerate(rows)))
    exact(sum(len(items) for items in groups.values()), 56)
    return groups


def evidence(tag, groups):
    """Read the original grouped chain once, before starting that cohort."""
    published = source(tag)
    folder = Path("/audit") / tag
    directory(folder)
    exact(field.sealed(folder / ("upstream.json" if tag == "E" else "paired.json")), published)
    cohort = {"E": selection, "G": sample, "M": remaining}[tag]
    cases = groups[tag][: SIZES[tag][0]]
    if tag == "E":
        exact(acquire.checksum(materials.PIN), materials.PIN_SHA)
        locks = load(materials.PIN)
    else:
        locks = reservoir.locks(cohort)
    link = published["locations"]
    inputs = []
    for n, (case, prior) in enumerate(zip(cases, published["rows"], strict=True), 1):
        exact(
            [case["project"], len(case["failed"]), len(case["controls"])],
            ["django/django", prior["defects"], prior["controls"]],
        )
        base = case["base"]
        path = upstream.ARCHIVES / tag / (base + ".tar.gz")
        exact(acquire.checksum(path), locks[base])
        pair = {}
        for side in judge.SIDES:
            old = field.sealed(folder / f"{n:02d}-{side}.json")
            exact(
                old,
                dict(n=n, side=side, source=locks[base], previous=link, record=old["record"]),
            )
            link = digest(old)
            pair[side] = old["record"]
        exact(judge.verify(pair, case), prior["outcome"])
        inputs.append((case, path, pair))
    exact(link, published["seal"])
    return inputs


def exercise(case, archive, fixed, record):
    # Run the original grader unmodified, then take the same exact wheel, test
    # tree and spec into one fresh offline installation per selected method.
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp)
        upstream.unpack(archive, case["base"], root / "source")
        exact(oracle.evaluate(root, case, fixed), record, "GROUP_DRIFT")
        spec = field.sealed(root / "input.json")
        exact(spec["labels"], oracle.labels(case))
        observations = []
        for i, label in enumerate(spec["labels"]):
            target = root / f"single-{i}.json"
            packet.save(target, packet.encode(dict(spec, labels=[label])))
            observation = oracle.launch(
                "test",
                {
                    "/artifact": root / "dist",
                    "/tests": root / "tests",
                    "/spec": target,
                    "/runner.py": lab.HERE / "event_runner.py",
                    "/original.py": oracle.HERE / "runner.py",
                },
            )
            outcomes.validate(observation, 1)
            observations.append(observation)
        return observations


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("verify", "grade", "audit", "rebuild"))
    folder = upstream.GRADED
    directory(folder)
    code = link = identity()
    order = [
        f"{tag}-{n:02d}-{side}.json"
        for tag, (size, _, _) in SIZES.items()
        for n in range(1, size + 1)
        for side in judge.SIDES
    ] + [REPORT]
    entries = sorted(p.name for p in folder.iterdir())
    exact(entries, sorted(order[: len(entries)]))
    groups = cohorts()
    if mode == "verify":
        for tag in PUBLISHED:
            exact(len(evidence(tag, groups)), SIZES[tag][0])
        print("READY", len(order) - 1, code, flush=True)
        return
    rows = []
    names = [REPORT]
    for tag in PUBLISHED:
        for n, (case, archive, pair) in enumerate(evidence(tag, groups), 1):
            singles = {}
            for side in judge.SIDES:
                name = f"{tag}-{n:02d}-{side}.json"
                names.append(name)
                path = folder / name
                record = pair[side]
                meta = dict(tag=tag, n=n, side=side, group=digest(record), previous=link)
                if (mode == "grade" and not path.exists()) or mode == "rebuild":
                    observations = exercise(case, archive, side == "fixed", record)
                    exact(identity(), code)
                    expected = dict(meta, observations=observations)
                    if mode == "grade":
                        field.commit(path, expected)
                    else:
                        exact(field.sealed(path), expected, "INDIVIDUAL_DRIFT")
                stored = field.sealed(path)
                singles[side] = stored["observations"]
                exact(stored, dict(meta, observations=singles[side]))
                link = digest(stored)
                if mode != "audit":
                    print("LABELS", tag, n, side, flush=True)
            rows.append(dict(tag=tag, n=n, pair=pair, singles=singles))
    output = dict(version=code, seal=link, rows=rows, results=summarize(rows))
    reviewed(output)
    upstream.compare(REPORT, output, mode == "grade")
    exact(sorted(names), sorted(order))
    exact(sorted(p.name for p in folder.iterdir()), sorted(names))
    print("INDIVIDUAL", len(rows), digest(output), flush=True)


if __name__ == "__main__":
    lab.isolated(main)
