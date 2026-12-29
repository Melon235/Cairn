"""Secondary paired-rank breakdown. No new requests and no change to the screen."""

from collections import Counter

from cloud.codex.p21.core import digest, disconnected, exact, load, need, raw

from . import anchor, common, mechanism, probes, scoring


def compare(a, b):
    # Both measures refer to the exact same messages. Determine if a top-1
    # loss is a lower available hit or a target missing from the shown list.
    counts = Counter()
    for candidate, reference in zip(a, b, strict=True):
        for field in ("first", "five"):
            code = candidate[field] * 2 + reference[field]
            counts[field + "_" + ("neither", "baseline", "candidate", "both")[code]] += 1
        if reference["first"] and not candidate["first"]:
            counts["displaced" if candidate["five"] else "absent"] += 1
        if reference["five"] and not candidate["five"] and reference["three"]:
            counts["lost_in_top_three"] += 1
    return dict(counts)


def explain():
    baseline = load(common.HERE / "mechanism.json")
    exact(digest(baseline), anchor.MECHANISM)
    result = mechanism.run("long", audit=True)
    exact(result["seal"], baseline["roots"]["long"])
    exact(result["version"], baseline["code"])
    labels = probes.pinned()
    keys = {n: probes.obtain(labels, "long", n, label=True) for n in range(1, 9)}
    observations = {(r["n"], r["variant"]): r["data"] for r in result["rows"]}
    exact(scoring.reports(observations, keys), baseline["long"])
    summary = {}
    for scope in ("scope", "whole"):
        ids = [i for i, label in keys.items() if label["scope"] == scope]
        source = [(i, t) for i in ids for t in probes.TYPES]
        points = {
            method: [
                scoring.point(observations[i, t]["row"], method, keys[i]["target"])
                for i, t in source
            ]
            for method in scoring.READERS
        }
        pairs = {k: compare(points["candidate"], points[k]) for k in scoring.READERS[1:]}
        # Use the four original issues, not 12 independent replications.
        deltas = {}
        for k in pairs:
            diffs = []
            for start in range(0, 12, 3):
                diffs.append(
                    sum(
                        points["candidate"][i]["first"] - points[k][i]["first"]
                        for i in range(start, start + 3)
                    )
                )
            deltas[k] = sorted(diffs)
        summary[scope] = dict(pairs=pairs, issue_net=deltas)
    return summary


if __name__ == "__main__":
    disconnected()
    need(not common.OUT.exists())
    print(raw(explain()).decode())
