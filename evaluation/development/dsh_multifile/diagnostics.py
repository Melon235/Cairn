"""Supplemental file-flow accounting. Does not import the scorer or alter its verdict."""

import argparse
import hashlib
import json
import os
import re
import statistics
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def load(name):
    return json.loads((ROOT / name).read_bytes())


def file_hash(name):
    return hashlib.sha256((ROOT / name).read_bytes()).hexdigest()


def account(case, data, facts, result):
    key = case["id"]
    actual = {}
    for r in data["timing"]:
        if r["id"] == key and r["phase"] == "primary":
            assert r["mode"] not in actual
            actual[r["mode"]] = r
    assert set(actual) == {"lexical", "atlas-required"}
    assert all(
        r["task_hash"] == case["task_hash"] and not r["counters"]["reasons"]
        for r in actual.values()
    )
    full = actual["atlas-required"]
    assert full["counters"]["ordering"] == "RERANKER" and full["counters"]["current"]
    assert full["counters"]["dense_hits"] and full["counters"]["scored"]
    (control,) = [r for r in data["controls"] if r["id"] == key]
    (pair,) = [p for p in result["pairs"] if p["id"] == key]
    gold = set(case["expected"])
    local = set(actual["lexical"]["visible"])
    mixed = set(full["visible"])
    catalog = set(data["catalog"])
    for path in catalog | gold:
        assert re.fullmatch(r"[a-f0-9]{16}", path)
    assert local | mixed <= catalog
    assert len(gold) == pair["targets"]
    assert pair["reachable"] == len(gold & catalog)
    assert case["pr"] == pair["pr"]
    a = control["arms"]
    assert list(actual["lexical"]["visible"]) == a["lexical"]["visible"]
    assert list(full["visible"]) == a["rrf_bge"]["visible"]
    counts = Counter()
    for arm, stats in pair["scores"].items():
        pathlist = a[arm]["visible"]
        assert len(pathlist) == len(set(pathlist)) <= 8 and set(pathlist) <= catalog
        right = [int(p in gold) for p in pathlist]
        assert stats == [sum(right), len(pathlist), sum(right[:3]), sum(right[:1])]
        counts[arm + "_correct"] += sum(right)
        counts[arm + "_first3"] += sum(right[:3])
        counts[arm + "_first"] += sum(right[:1])
        counts[arm + "_shown"] += len(right)
    assert pair["changes"]["full_vs_local"] == [
        len(gold & (mixed - local)),
        len(gold & (local - mixed)),
    ]
    binding_only = set(facts["binding_only"])
    with_binding = set(facts["with_binding"])
    assert binding_only <= with_binding <= catalog
    counts["targets"] = len(gold)
    counts["absent"] = len(case["absent"])
    counts["reachable"] = len(gold & catalog)
    counts["both"] = len(gold & local & mixed)
    counts["new"] = len(gold & (mixed - local))
    counts["lost"] = len(gold & (local - mixed))
    counts["binding_only_targets"] = len(gold & binding_only)
    counts["with_binding_targets"] = len(gold & with_binding)
    for arm in ("lexical", "rrf_bge"):
        view = a[arm]
        keyset = set(view["visible"])
        offered = set(view["offered"])
        assert keyset <= offered <= catalog
        counts[arm + "_not_offered"] = len((gold & catalog) - offered)
        counts[arm + "_not_displayed"] = len(gold & (offered - keyset))
        counts[arm + "_binding_only"] = len(gold & keyset & binding_only)
        counts[arm + "_with_binding"] = len(gold & keyset & with_binding)
        counts[arm + "_binding_in_excerpt"] = len(gold & set(view["binding"]) & with_binding)
        counts[arm + "_locator_hits"] = len(gold & set(view["locator"]))
        counts[arm + "_shared_hits"] = len(gold & set(view["shared"]))
        counts[arm + "_bridge_hits"] = len(gold & keyset & set(view["bridges"]))
    dense, sparse, fused = [gold & set(control["pools"][k]) for k in ("dense", "bm25", "rrf")]
    for label, subset in (
        ("dense_only", dense - sparse),
        ("sparse_only", sparse - dense),
        ("overlap", sparse & dense),
    ):
        counts[label + "_pool"] = len(subset)
        counts[label + "_fused"] = len(subset & fused)
        counts[label + "_parent"] = len(subset & set(a["rrf_bge"]["parents"]))
        counts[label + "_delivered"] = len(subset & mixed)
        counts[label + "_new"] = len(subset & (mixed - local))
    parents = gold & set(a["rrf_bge"]["parents"])
    counts["parent_hits"] = len(parents)
    counts["parent_displayed"] = len(parents & mixed)
    counts["new_not_parent"] = len((gold & (mixed - local)) - parents)
    counts["displayed_outside_both_pools"] = len((gold & mixed) - (dense | sparse))
    counts["local_prompt"] = actual["lexical"]["prompt_bytes"]
    counts["full_prompt"] = full["prompt_bytes"]
    return counts


def compute():
    result = load("results.json")
    assert result["selection_sha256"] == file_hash("selection.json")
    groups = {}
    delays = {}
    for p in load("selection.json")["projects"]:
        name = p["project"]
        file = f"evidence/{name}.json"
        assert result["evidence_sha256"][name] == file_hash(file)
        data = load(file)
        fact = load(f"facts/{name}.json")
        for mode in ("lexical", "atlas-required"):
            changed = sum(not row["stable"] for row in data["timing"] if row["mode"] == mode)
            assert result["groups"][name]["timing"][mode]["changed_views"] == changed
        assert fact["fact_hash"] == data["publication"]["facts_sha256"]
        assert fact["snapshot"] == data["identity"]["snapshot"]
        assert fact["counts"]["source_checked"] == len(data["catalog"])
        warm = [
            r
            for r in data["timing"]
            if r["mode"] == "atlas-required"
            and r["phase"] != "direct"
            and r["counters"]["reader"]["ordinal"] > 1
        ]
        assert len(warm) == 18
        for row in warm:
            timings = row["counters"]["timings"]
            assert timings["gpu_resident"]
            delays.setdefault(name, []).append(row["wall_ms"] - timings["total_ms"])
        for case in p["cases"]:
            counts = account(case, data, fact, result)
            segments = ["all", case["stratum"], name]
            if case["stratum"] != "2":
                segments += ["complex", name + "_complex"]
            for segment in segments:
                groups.setdefault(segment, Counter()).update(counts)
    assert set(groups) == set(result["groups"])
    for key, counts in groups.items():
        published = result["groups"][key]
        for k in ("targets", "reachable", "absent"):
            assert published[k] == counts[k]
        for arm in result["pairs"][0]["scores"]:
            summary = published["arms"][arm]
            pairs = {
                "correct": "correct",
                "returned": "shown",
                "top1": "first",
                "correct3": "first3",
            }
            for metric, tally in pairs.items():
                assert summary[metric] == counts[arm + "_" + tally]
        assert counts["new"] == published["effects"]["full_vs_local"]["gains"]
        assert counts["lost"] == published["effects"]["full_vs_local"]["losses"]
        assert counts["local_prompt"] == published["timing"]["lexical"]["prompt_bytes"]
        assert counts["full_prompt"] == published["timing"]["atlas-required"]["prompt_bytes"]
    compact = {
        k: {
            m: v
            for m, v in r.items()
            if not m.endswith(("_first3", "_first", "_shown", "_correct"))
        }
        for k, r in groups.items()
    }
    delays["all"] = [v for values in delays.values() for v in values]
    return dict(
        groups=compact,
        median_outside_atlas_ms={k: round(statistics.median(v), 3) for k, v in delays.items()},
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions")
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--create", action="store_true")
    args = parser.parse_args()
    out = compute()
    if args.create:
        with (ROOT / "diagnostics.json").open("x") as dest:
            json.dump(out, dest, sort_keys=True, indent=2)
            dest.write("\n")
    assert out == load("diagnostics.json")
    print("verified paired file counts and diagnostic stages", len(out["groups"]))
