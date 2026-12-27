"""Post-seal comparison with a separate denominator for reused Django tasks."""

import json
import os
import sys

from cloud.codex.p20.blind import packet, results
from cloud.codex.p20.blind.acquire import BASE, load, private, regular
from cloud.codex.p20.blind.packet import save
from cloud.codex.p20.blind.results import sealed
from cloud.codex.p20.selection import digest, require

from . import materials, run

FIRST = "06b13e31c68afb5944210fb2ec9f1d6460b8e488081fb07156d481e4bd51ed98"


def prepared(mode):
    require(mode in run.MODES, "Unrecognized mode")
    control = mode == "contrast"
    folder = BASE / "contrast" if control else materials.ROOT / "predictions"
    expected = {"start", "complete", *(f"{n:02}.json" for n in range(1, 25))}
    require({p.name for p in folder.iterdir()} == expected, "Incomplete observations")
    original = sealed(folder / "start")
    require(original == run.start(mode, run.identity()), "Version changed")
    previous = digest(original)
    root = packet.ROOT if control else materials.ROOT / "subject"
    inputs = []
    for n in range(1, 25):
        record, tree = run.check(mode, root / f"{n:02}")
        data, previous = run.link(
            folder / f"{n:02}.json",
            dict(ordinal=n, previous=previous),
            record,
            tree,
        )
        inputs.append((record, tree, data, previous))
    require(sealed(folder / "complete") == previous.encode(), "Broken observation chain")
    return inputs


def compare(data, old):
    for method in ("guided", "handoff"):
        require(
            data[method]["candidates"] == old[method]["candidates"]
            and data[method]["size"] == old[method]["size"],
            "Original ordered files or byte counts changed",
        )
    require(data["before"] == old["route"], "Changed legacy route")


def score(mode):
    observations = prepared(mode)
    control = mode == "contrast"
    cases = load(BASE) if control else materials.cases()
    code = packet if control else materials
    original = "0" * 64
    rows = []
    for n, (case, obs) in enumerate(zip(cases, observations, strict=True), 1):
        record, tree, data, previous = obs
        require(code.capture(n, case) == (record, tree), "Reconstruction failed")
        if control:
            raw = sealed(BASE / "predictions" / f"{n:02}.json")
            proof = json.loads(raw)
            require(
                proof["previous"] == original and proof["data"]["input"] == data["input"],
                "Original run changed",
            )
            original = digest(raw)
            if data["status"] == "OK":
                compare(data, proof["data"])
        row = dict(
            n=n,
            project=case["group" if control else "project"],
            files=len(tree),
            in_scope=int(case["target"] in tree),
            status=data["status"],
            before=data.get("before", ""),
            after=data.get("route", ""),
            arrivals=data["arrivals"],
        )
        for method in run.METHODS:
            metrics = results.rank(data, digest(case["target"].encode()), method)
            row.update({method + "_" + k: v for k, v in metrics.items()})
        rows.append({**row, "seal": previous})
    require(not control or original == FIRST, "Wrong first study")
    return rows


def show(rows):
    for method in run.METHODS:
        print(method, results.counts(rows, method))
    print("messages", sum(r["arrivals"] for r in rows))
    print("out_of_scope", sum(1 - r["in_scope"] for r in rows))
    for name in dict.fromkeys(r["project"] for r in rows):
        subset = [r for r in rows if r["project"] == name]
        print(
            name,
            *[
                (v["first"], v["five"], v["miss"], v["empty"], v["failed"])
                for v in [results.counts(subset, m) for m in run.METHODS]
            ],
        )


def publish(mode):
    rows = score(mode)
    output = results.export(rows)
    # Private output pending a separate review. No deployment or overwriting of results.
    root = private(materials.ROOT / "review")
    name = root / (mode + ".csv")
    if not name.exists():
        save(name, output)
    require(regular(name).read_bytes() == output, "Review changed")
    print(mode, rows[-1]["seal"], digest(output))
    show(rows)


if __name__ == "__main__":
    os.umask(0o077)
    require(
        __debug__
        and len(sys.argv) == 2
        and sys.argv[1] in run.MODES
        and not os.getenv("GITHUB_ACTIONS"),
        "Invalid role",
    )
    publish(sys.argv[1])
