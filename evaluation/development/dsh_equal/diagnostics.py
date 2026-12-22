"""Post-score attribution of visible files. Never infer hidden filenames or model use."""

import json
from collections import Counter
from pathlib import Path
from statistics import median

ARMS = {"lexical": "L", "vector": "V", "atlas-required": "H"}


def channel(row, file):
    if file["rank"] is None:
        return "no_parent"
    index = file["rank"] - 1
    stats = row["counters"]
    flags = stats["parent_channels"][index]
    trace = stats["parent_flow"][index]
    source = ("D" if flags["dense"] else "") + ("S" if flags["bm25"] else "")
    overlap = "lexical" if trace["lexical"] else "other"
    return f"{source} {overlap} {trace['signal']}"


def profile(rows, targets):
    first = [r for r in rows if r["phase"] == "primary"]
    assert len(rows) == 108 and len(first) == len(targets) == 36
    counts = Counter()
    outcomes = Counter()
    shown = Counter()
    correct = {}
    for row in first:
        query = row["id"]
        s = row["counters"]
        for key in ("parents", "admitted", "scored", "dense_hits", "bm25_hits"):
            counts[key] += s[key]
        counts["guarded_tasks"] += bool(s["lexical_protection"])
        counts.update(g["reason"] for g in s["lexical_protection"])
        outcomes.update(p["state"] for p in s["parent_flow"])
        for item in row["files"]:
            tag = channel(row, item)
            shown[tag] += 1
            if item["path"] in targets[query]:
                correct[query, item["path"]] = tag
    return dict(
        primary=counts,
        queries=len(rows),
        rankings=Counter(r["ranking"] for r in rows),
        with_dense=sum(r["counters"]["dense_hits"] > 0 for r in rows),
        with_sparse=sum(r["counters"]["bm25_hits"] > 0 for r in rows),
        with_scores=sum(r["counters"]["scored"] > 0 for r in rows),
        max_json=max(r["json_bytes"] for r in rows),
        max_prompt=max(r["prompt_bytes"] for r in rows),
        parent_outcomes=outcomes,
        displayed_channels=shown,
        correct_channels=Counter(correct.values()),
    ), correct


def describe(folder):
    projects = json.loads((folder / "selection.json").read_bytes())["projects"]
    result = json.loads((folder / "results.json").read_bytes())
    targets = {c["id"]: set(c["expected"]) for p in projects for c in p["cases"]}
    rows = []
    for p in projects:
        evidence = folder / "evidence" / (p["project"] + ".json")
        rows.extend(json.loads(evidence.read_bytes())["timing"])
    profiles, correct, changes = {}, {}, {}
    for mode, arm in ARMS.items():
        records = [r for r in rows if r["mode"] == mode]
        profiles[arm], correct[arm] = profile(records, targets)
        assert len(correct[arm]) == result["overall"]["modes"][arm]["hits"]
    for pair, scores in result["overall"]["paired"].items():
        after, before = pair.split("-")
        a, b = correct[before], correct[after]
        gained = Counter(b[t] for t in b.keys() - a.keys())
        lost = Counter(a[t] for t in a.keys() - b.keys())
        assert (
            sum(gained.values()) == scores["gains"] and sum(lost.values()) == scores["losses"]
        )
        delta = []
        for task in result["cases"]:
            left, right = task["modes"][before], task["modes"][after]
            assert left["cold"] == right["cold"]
            if not left["cold"]:
                delta.append(right["wall_ms"] - left["wall_ms"])
        changes[pair] = dict(
            gained=gained,
            lost=lost,
            warm=len(delta),
            slower=sum(x > 0 for x in delta),
            median_delta_ms=round(median(delta), 3),
        )
    overlaps = Counter(
        "".join(k for k in "LVH" if (query, path) in correct[k]) or "none"
        for query, paths in targets.items()
        for path in paths
    )
    assert sum(overlaps.values()) == result["overall"]["targets"]
    return dict(overlap=overlaps, arms=profiles, changes=changes)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    print(json.dumps(describe(Path(__file__).resolve().parent), sort_keys=True, indent=2))
