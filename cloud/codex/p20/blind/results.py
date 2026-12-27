"""Reconstruct the complete blinded run before intersecting ranks with the answer key."""

import csv
import io
import json
import re
from dataclasses import dataclass

from cloud.codex.p20.selection import digest, has_path, require

from .acquire import BASE, LOCK, WHEELS, checksum, load, regular
from .packet import ROOT, capture, check, encode
from .run import READER, pinned, review

LOCK_SHA = "c56fb5b0a2b0828c1131e09e1422b0fa52fc41c3d935eeaed779c3880d00f633"
WHEEL_SHA = "b7289b2a40ba5308b5f2348f41fdc2b9b1a4596a0c656409a9d75b7faadd13a6"
METHODS = ("guided", "handoff")


@dataclass
class Observation:
    ordinal: int
    case: dict
    data: dict
    files: int
    seal: str


def sealed(path):
    require(regular(path).stat().st_mode & 0o377 == 0, "Unsealed observation")
    return path.read_bytes()


def inventory(directory):
    paths = [f"{i:02}.json" for i in range(1, 25)]
    require(
        directory.resolve() == directory
        and sorted(p.name for p in directory.iterdir()) == paths + ["complete"],
        "Complete blind inventory required",
    )
    terminal = sealed(directory / "complete").decode("ascii")
    require(re.fullmatch(r"[a-f0-9]{64}", terminal), "Invalid terminal")
    return terminal


def chain(raw, i, harness, previous, record, tree):
    row = json.loads(raw)
    data = row["data"]
    require(
        record["ordinal"] == i
        and raw
        == encode(
            dict(reader=READER, ordinal=i, previous=previous, harness=harness, data=data)
        ),
        "Broken prediction chain",
    )
    review(data, record, tree)
    return data, digest(raw)


def recover():
    directory = BASE / "predictions"
    terminal = inventory(directory)
    harness = pinned()
    require(checksum(WHEELS) == WHEEL_SHA and checksum(LOCK) == LOCK_SHA, "Lock drift")
    previous = "0" * 64
    observations = []
    for i, case in enumerate(load(BASE), 1):
        record, tree = check(ROOT / f"{i:02}")
        require((record, tree) == capture(i, case), "Issue reconstruction failed")
        raw = sealed(directory / f"{i:02}.json")
        data, previous = chain(raw, i, harness, previous, record, tree)
        observations.append(Observation(i, case, data, len(tree), previous))
    require(len(observations) == 24 and previous == terminal, "Prediction terminal mismatch")
    return observations


def rank(data, target, method):
    # A technical failure is never a hit, a deliberate abstention or zero-byte evidence.
    if data["status"] != "OK":
        return {"rank": 0, "count": "", "bytes": "", "other": ""}
    view = data[method]
    items = view["candidates"]
    positions = [i for i, (k, n) in enumerate(items, 1) if k == target]
    return {
        "rank": positions[0] if positions else 0,
        "count": len(items),
        "bytes": view["size"],
        "other": sum(n for k, n in items if k != target),
    }


def score(observation):
    case = observation.case
    data = observation.data
    row = dict(
        n=observation.ordinal,
        module=case["group"],
        version=case["version"],
        path=int(has_path(case["text"])),
        files=observation.files,
        status=data["status"],
        route=data.get("route", ""),
        arrivals=data["arrivals"],
    )
    target = digest(case["target"].encode())
    for method in METHODS:
        for col, value in rank(data, target, method).items():
            row[f"{method}_{col}"] = value
    return {**row, "seal": observation.seal}


def export(rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=rows[0].keys(), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("ascii")


def counts(rows, method):
    correct = [r[method + "_rank"] for r in rows]
    ok = [r for r in rows if r["status"] == "OK"]
    return {
        "first": correct.count(1),
        "five": sum(0 < n <= 5 for n in correct),
        "any": sum(bool(n) for n in correct),
        "miss": sum(bool(r[method + "_count"]) and not r[method + "_rank"] for r in ok),
        "empty": sum(not r[method + "_count"] for r in ok),
        "failed": len(rows) - len(ok),
        "other": sum(r[method + "_other"] for r in ok),
        "bytes": sum(r[method + "_bytes"] for r in ok),
    }


def report(rows):
    groups = {"all": rows}
    for key in ("module", "path", "route"):
        for value in sorted({r[key] for r in rows}):
            groups[f"{key}={value}"] = [r for r in rows if r[key] == value]
    for key, group in groups.items():
        print(key, len(group), *(counts(group, m) for m in METHODS))
    for limit in (1, 5):
        paired = [(0 < r["guided_rank"] <= limit, 0 < r["handoff_rank"] <= limit) for r in rows]
        print("PAIRED", limit, [paired.count(p) for p in ((1, 1), (1, 0), (0, 1), (0, 0))])
    print("MESSAGES", sum(r["arrivals"] for r in rows))


if __name__ == "__main__":
    scored = [score(o) for o in recover()]
    report(scored)
    print("PREDICTIONS", scored[-1]["seal"], "CSV", digest(export(scored)))
