"""Offline file-label judge. Standard library only, on path-pseudonymized evidence."""

import argparse
import math
import os
import statistics
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from trace_audit import (  # noqa: E402
    ARMS,
    BLOCK,
    MODES,
    POOLS,
    read,
    sha,
    stamp,
    validate,
    write,
)

# Eight primary paired tests. The first two columns define before and after.
EFFECTS = {
    "full_vs_local": ("lexical", "rrf_bge"),
    "vector": ("sparse", "rrf"),
    "vector_bge": ("sparse_bge", "rrf_bge"),
    "bm25": ("dense", "rrf"),
    "bm25_bge": ("dense_bge", "rrf_bge"),
    "bge_sparse": ("sparse", "sparse_bge"),
    "bge_dense": ("dense", "dense_bge"),
    "bge_fused": ("rrf", "rrf_bge"),
}
EXTRA = {
    "bge_order": ("rrf", "rrf_order"),
    "bge_scores": ("rrf_order", "rrf_bge"),
    "reserve_local": ("before_reserve_local", "lexical"),
    "reserve_full": ("before_reserve_bge", "rrf_bge"),
}


def ratio(a, b):
    return round(a / b, 6) if b else None


def dist(values):
    seq = sorted(values)
    if not seq:
        return {"n": 0}
    return dict(
        n=len(seq),
        median=round(statistics.median(seq), 3),
        p95=seq[math.ceil(0.95 * len(seq)) - 1],
        maximum=seq[-1],
    )


def quality(names, targets):
    chosen = list(dict.fromkeys(names))
    gold = set(targets)
    hits = [idx + 1 for idx, x in enumerate(chosen) if x in gold]
    return dict(
        returned=len(chosen),
        correct=len(hits),
        top1=int(1 in hits),
        correct3=sum(i <= 3 for i in hits),
        correct5=sum(i <= 5 for i in hits),
        any=int(bool(hits)),
        complete=int(len(hits) == len(gold)),
    )


def aggregate(cases, arm):
    n = len(cases)
    metrics = [r["scores"][arm] for r in cases]
    total = {k: sum(m[k] for m in metrics) for k in metrics[0]}
    h = total["correct"]
    return dict(
        **total,
        precision=ratio(h, total["returned"]),
        p3=ratio(total["correct3"], 3 * n),
        p5=ratio(total["correct5"], 5 * n),
        recall=ratio(h, sum(r["targets"] for r in cases)),
        reachable_recall=ratio(h, sum(r["reachable"] for r in cases)),
        macro_recall=round(
            statistics.mean(r["scores"][arm]["correct"] / r["targets"] for r in cases), 6
        ),
    )


def sign_test(up, down):
    n = up + down
    return min(1.0, 2 * sum(math.comb(n, k) for k in range(min(up, down) + 1)) / 2**n)


def changes(cases, pair):
    a, b = pair
    delta = [r["scores"][b]["correct"] - r["scores"][a]["correct"] for r in cases]
    gained = sum(len(r["hits"][b] - r["hits"][a]) for r in cases)
    lost = sum(len(r["hits"][a] - r["hits"][b]) for r in cases)
    assert gained - lost == sum(delta)
    up, down = sum(d > 0 for d in delta), sum(d < 0 for d in delta)
    projects = sorted({r["project"] for r in cases})
    by = {
        p: sum(d for r, d in zip(cases, delta, strict=True) if r["project"] == p)
        for p in projects
    }
    d3 = sum(r["scores"][b]["correct3"] - r["scores"][a]["correct3"] for r in cases)
    return dict(
        delta=sum(delta),
        gains=gained,
        losses=lost,
        better=up,
        same=len(cases) - up - down,
        worse=down,
        by_project=by,
        delta3=d3,
    )


def primary_tests(results):
    p = {k: sign_test(results[k]["better"], results[k]["worse"]) for k in EFFECTS}
    prior = 0.0
    for i, k in enumerate(sorted(p, key=p.get)):
        prior = max(prior, min(1, (len(p) - i) * p[k]))
        row = results[k]
        observed = (
            row["delta"] > 0
            and row["delta3"] >= 0
            and sum(d > 0 for d in row["by_project"].values()) >= 2
        )
        row.update(
            sign_p=round(p[k], 8),
            holm=round(prior, 8),
            observed=observed,
            supported=observed and prior <= 0.05,
        )


def time_summary(rows):
    by = {}
    for mode in MODES:
        one = [r for r in rows if r["mode"] == mode]
        direct = [r for r in one if r["phase"] == "direct"]
        first = [r for r in one if r["phase"] == "primary"]
        start = [r for r in one if r.get("startup_ms") is not None]
        warm = [
            r for r in one if r["phase"] != "direct" and r["counters"]["reader"]["ordinal"] > 1
        ]
        effect = {
            "direct": dist(r["wall_ms"] for r in direct),
            "reader_start_ms": dist(r["startup_ms"] for r in start),
            "first": dist(r["wall_ms"] for r in start),
            "primary": dist(r["wall_ms"] for r in first),
            "subsequent": dist(r["wall_ms"] for r in warm),
            "unrepeated": dist(r["wall_ms"] for r in warm if r["phase"] == "primary"),
            "repeat": dist(r["wall_ms"] for r in warm if r["phase"] == "repeat"),
            "prompt_bytes": sum(r["prompt_bytes"] for r in first),
            "json_bytes": sum(r["json_bytes"] for r in first),
            "prompt": dist(r["prompt_bytes"] for r in first),
            "changed_views": sum(not r["stable"] for r in one),
        }
        if mode == "atlas-required":
            times = [r["counters"]["timings"] for r in warm]
            effect["reused"] = sum(
                t["embedding_reused"] and t["reranker_reused"] for t in times
            )
            effect["timings"] = (
                {k: dist(t[k] for t in times) for k in times[0] if k.endswith("_ms")}
                if times
                else {}
            )
        by[mode] = effect
    return by


def case_scores(project, case, control, catalog):
    gold = set(case["expected"])
    scores, hits = {}, {}
    arms = control["arms"]

    def record(name, seq):
        scores[name] = quality(seq, gold)
        hits[name] = set(seq) & gold

    for k, arm in arms.items():
        record(k, arm["visible"])
        if k in ("lexical", "rrf_bge"):
            for key in ("offered", "locator", "shared", "binding"):
                record(k + "_" + key, arm[key])
        if k in ("sparse", "dense", "rrf", "sparse_bge", "dense_bge", "rrf_bge"):
            record(k + "_parents", arm["parents"])
    for k in POOLS:
        record(k + "_pool", control["pools"][k])
    flow = Counter()
    full = arms["rrf_bge"]
    for name, step in zip(full["parents"], full["flow"], strict=True):
        flow["all_" + step["state"]] += 1
        if name in gold:
            flow["correct_" + step["state"]] += 1
            flow["signal_" + step["signal"]] += 1
            if not step["lexical"]:
                flow["outside_local"] += 1
                if name in full["visible"]:
                    flow["outside_local_shown"] += 1
    reachable = gold.intersection(catalog)
    assert not set(case["absent"]) & catalog
    assert all(h <= reachable for h in hits.values())
    assert (
        hits["rrf_bge"] <= hits["rrf_bge_offered"]
        and hits["lexical"] <= hits["lexical_offered"]
    )
    return dict(
        project=project,
        id=case["id"],
        pr=case["pr"],
        stratum=case["stratum"],
        targets=len(gold),
        absent=len(case["absent"]),
        reachable=len(reachable),
        scores=scores,
        hits=hits,
        flow=flow,
        branch_ms=control["branch_ms"],
        warm=control["warm"],
        control_bytes={k: arm["bytes"] for k, arm in arms.items()},
    )


def summarize(cases, timeline, *, primary=False):
    ids = {r["id"] for r in cases}
    rows = [r for r in timeline if r["id"] in ids]
    totals = {k: sum(r[k] for r in cases) for k in ("targets", "absent", "reachable")}
    arms = {k: aggregate(cases, k) for k in cases[0]["scores"]}
    effects = {k: changes(cases, pair) for k, pair in {**EFFECTS, **EXTRA}.items()}
    if primary:
        primary_tests(effects)
    branch = {
        k: dist(r["branch_ms"][k] for r in cases if r["warm"]) for k in cases[0]["branch_ms"]
    }
    return dict(
        n=len(cases),
        **totals,
        arms=arms,
        effects=effects,
        timing=time_summary(rows),
        diagnostic_warm_ms=branch,
        control_bytes={k: sum(c["control_bytes"][k] for c in cases) for k in ARMS},
        flow=dict(sum((c["flow"] for c in cases), Counter())),
    )


def compute(root):
    frozen = read(root, "selection.json")
    cases, timeline, hashes = [], [], {}
    names = [p["project"] for p in frozen["projects"]]
    assert 0 < len(names) == len(set(names)) <= 3
    for project in frozen["projects"]:
        name = project["project"]
        file = root / "evidence" / (name + ".json")
        hashes[name] = sha(file.read_bytes())
        d = read(file.parent, file.name)
        assert d["selection"] == stamp(project)
        info = d["identity"]
        assert (
            info["head"] == project["base"]
            and info["queries_sha256"] == project["queries_sha256"]
        )
        assert info["project"] == name and info["gpu_idle_seconds"] == 30 and info["width"] == 5
        assert [r["stratum"] for r in project["cases"]] == list(BLOCK) * 2
        assert all(
            t["head"] == info["head"] and t["revision"] == info["revision"]
            for t in d["timing"] + d["controls"]
        )
        catalog = set(d["catalog"])
        assert (
            len(catalog)
            == len(d["catalog"])
            == d["publication"]["files"]
            == d["publication"]["created"]
        )
        assert d["publication"]["commits"] == project["history"] == 256
        validate(project["cases"], d["timing"], d["controls"], catalog, 5)
        timeline += d["timing"]
        for label, ctrl in zip(project["cases"], d["controls"], strict=True):
            n = len(label["expected"])
            assert len(set(label["expected"])) == n and 2 <= n <= 8 and label["test_count"] >= 1
            assert label["stratum"] == ("2" if n == 2 else "3-4" if n < 5 else "5-8")
            assert (
                set(label["absent"]) <= set(label["expected"]) and 3 * len(label["absent"]) <= n
            )
            cases.append(case_scores(name, label, ctrl, catalog))
    assert len({r["id"] for r in cases}) == len(cases)
    hard = [r for r in cases if r["targets"] >= 3]
    assert len(hard) == 8 * len(names)
    groups = {
        "all": summarize(cases, timeline),
        "complex": summarize(hard, timeline, primary=len(names) == 3),
    }
    for k in ("2", "3-4", "5-8"):
        groups[k] = summarize([r for r in cases if r["stratum"] == k], timeline)
    for name in names:
        groups[name] = summarize([r for r in cases if r["project"] == name], timeline)
        groups[name + "_complex"] = summarize(
            [r for r in hard if r["project"] == name], timeline
        )
    pairs = []
    for row in cases:
        evidence = {
            k: [row["scores"][k][x] for x in ("correct", "returned", "correct3", "top1")]
            for k in ARMS
        }
        paired = {k: changes([row], v) for k, v in {**EFFECTS, **EXTRA}.items()}
        pairs.append(
            {k: row[k] for k in ("project", "id", "pr", "stratum", "targets", "reachable")}
            | dict(
                scores=evidence,
                changes={k: [e["gains"], e["losses"]] for k, e in paired.items()},
            )
        )
    return dict(
        selection_sha256=sha((root / "selection.json").read_bytes()),
        evidence_sha256=hashes,
        groups=groups,
        pairs=pairs,
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=HERE)
    parser.add_argument("--create", action="store_true")
    args = parser.parse_args()
    results = compute(args.root)
    if args.create:
        write(args.root / "results.json", results)
    assert results == read(args.root, "results.json")
    print("reproduced", len(results["pairs"]), stamp(results))
