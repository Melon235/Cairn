"""Exact changed-path judge. Operates on pseudonymous released evidence, with no model access."""

import argparse
import math
import os
import sys
from collections import Counter
from pathlib import Path
from statistics import mean, median

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from audit import COUNT, MODES, NAMES, STRATA, read, sha, stamp, validate, write  # noqa: E402
from seal import ATLAS, PRODUCT  # noqa: E402

COMPARISONS = (("L", "V"), ("V", "H"), ("L", "H"))


def ratio(hits, total):
    return round(hits / total, 8) if total else None


def quantiles(values):
    values = sorted(values)
    if not values:
        return dict(n=0, median=None, p95=None)
    return dict(
        n=len(values),
        median=round(median(values), 3),
        p95=values[math.ceil(len(values) * 0.95) - 1],
    )


def sign_test(wins, losses):
    n = wins + losses
    if not n:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(wins, losses) + 1))
    return min(1.0, 2 * tail / 2**n)


def holm(values):
    out = {}
    previous = 0
    for index, key in enumerate(sorted(values, key=values.get)):
        previous = min(1.0, max(previous, (len(values) - index) * values[key]))
        out[key] = previous
    return out


def analyze(task, rows, limit, catalog, facts):
    targets = set(task["expected"])
    assert len(targets) == len(task["expected"]) and 3 <= len(targets) <= 8
    assert task["stratum"] == ("3-4" if len(targets) <= 4 else "5-8")
    assert task["test_count"] and not set(task["absent"]) & catalog
    result = dict(
        id=task["id"],
        pr=task["pr"],
        stratum=task["stratum"],
        targets=len(targets),
        absent=len(task["absent"]),
        indexed=len(targets & catalog),
        limit=limit,
        attainable=min(limit, len(targets & catalog)),
        large_targets=len(targets & set(facts["large"])),
        constant_targets=len(targets & set(facts["constant"])),
        modes={},
    )
    for mode in MODES:
        sized, primary, repeat = [
            rows[task["id"], mode, phase] for phase in ("size", "primary", "repeat")
        ]
        files = primary["files"]
        shown = [f["path"] for f in files]
        assert len(shown) == len(set(shown)) == limit
        correct = [path for path in shown if path in targets]
        stats = primary["counters"]
        protected = [
            shown[item["position"] - 1]
            for item in stats["lexical_protection"]
            if item["position"]
        ]
        result["modes"][NAMES[mode]] = dict(
            correct=correct,
            shown=shown,
            hits=len(correct),
            top1=int(bool(set(shown[:1]) & targets)),
            top3=len(set(shown[:3]) & targets),
            top5=len(set(shown[:5]) & targets),
            locators=sum(f["locator"] for f in files),
            locator_hits=sum(f["locator"] and f["path"] in targets for f in files),
            constant_lines=sum(f["constant"] for f in files),
            constant_hits=sum(f["constant"] and f["path"] in targets for f in files),
            large_hits=len(set(correct) & set(facts["large"])),
            protected=protected,
            guard_count=len(stats["lexical_protection"]),
            protected_hits=len(set(protected) & targets),
            capacity=len(sized["files"]),
            admitted=stats["admitted"],
            admitted_hits=sum(f["rank"] is not None and f["path"] in targets for f in files),
            json_bytes=primary["json_bytes"],
            prompt_bytes=primary["prompt_bytes"],
            wall_ms=primary["wall_ms"],
            cold="startup_ms" in primary,
            repeated=primary["prompt_sha256"] == repeat["prompt_sha256"],
            same_order=[f["path"] for f in repeat["files"]] == shown,
            sized_prefix=[f["path"] for f in sized["files"]][:limit] == shown,
        )
    return result


def metrics(cases, mode):
    parts = [c["modes"][mode] for c in cases]

    def total(k):
        return sum(x[k] for x in parts)

    shown = sum(len(p["shown"]) for p in parts)
    gold = sum(c["targets"] for c in cases)
    hits = total("hits")
    n = len(cases)
    return dict(
        displayed=shown,
        hits=hits,
        precision=ratio(hits, shown),
        coverage=ratio(hits, gold),
        macro_coverage=round(mean(c["modes"][mode]["hits"] / c["targets"] for c in cases), 8),
        coverage_indexed=ratio(hits, sum(c["indexed"] for c in cases)),
        top1=total("top1"),
        top3=total("top3"),
        top5=total("top5"),
        p1=ratio(total("top1"), n),
        p3=ratio(total("top3"), 3 * n),
        p5=ratio(total("top5"), 5 * n),
        any_hit=sum(p["hits"] > 0 for p in parts),
        full_hit=sum(c["modes"][mode]["hits"] == c["targets"] for c in cases),
        guard_count=total("guard_count"),
        protected=sum(len(p["protected"]) for p in parts),
        protected_hits=total("protected_hits"),
        locator_hits=total("locator_hits"),
        locators=total("locators"),
        constant_lines=total("constant_lines"),
        constant_hits=total("constant_hits"),
        large_hits=total("large_hits"),
        admitted=total("admitted"),
        admitted_hits=total("admitted_hits"),
        size_pass_entries=total("capacity"),
        underfilled=sum(p["capacity"] < 6 for p in parts),
        prefix_changes=n - total("sized_prefix"),
        unstable_prompts=n - total("repeated"),
        unstable_order=n - total("same_order"),
        json_bytes=total("json_bytes"),
        prompt_bytes=total("prompt_bytes"),
        bytes_per_hit=ratio(total("prompt_bytes"), hits),
        wall_ms=quantiles(p["wall_ms"] for p in parts),
        warm_ms=quantiles(p["wall_ms"] for p in parts if not p["cold"]),
    )


def compare(cases, before, after):
    gains = losses = different = protected_lost = protected_displaced = 0
    deltas = []
    projects = Counter()
    reasons = {}
    for case in cases:
        a, b = case["modes"][before], case["modes"][after]
        delta = b["hits"] - a["hits"]
        deltas.append(delta)
        projects[case["project"]] += delta
        added = sorted(set(b["correct"]) - set(a["correct"]))
        lost = sorted(set(a["correct"]) - set(b["correct"]))
        gains += len(added)
        losses += len(lost)
        different += a["shown"] != b["shown"]
        protected_lost += len(set(a["protected"]) - set(b["shown"]))
        protected_displaced += sum(
            p in b["shown"] and b["shown"].index(p) > a["shown"].index(p)
            for p in a["protected"]
        )
        if added or lost:
            reasons[case["id"]] = dict(gained=added, lost=lost)
    wins = sum(d > 0 for d in deltas)
    lost_tasks = sum(d < 0 for d in deltas)
    top3 = sum(c["modes"][after]["top3"] - c["modes"][before]["top3"] for c in cases)
    assert gains - losses == sum(deltas)
    return dict(
        net=gains - losses,
        gains=gains,
        losses=losses,
        changed_lists=different,
        protected_lost=protected_lost,
        protected_later=protected_displaced,
        top3_change=top3,
        wins=wins,
        ties=len(deltas) - wins - lost_tasks,
        losses_by_task=lost_tasks,
        project_net=dict(projects),
        case_changes=reasons,
    )


def summarize(cases):
    total = len(cases)
    counts = {
        k: sum(c[k] for c in cases)
        for k in (
            "targets",
            "absent",
            "indexed",
            "attainable",
            "limit",
            "large_targets",
            "constant_targets",
        )
    }
    modes = {k: metrics(cases, k) for k in NAMES.values()}
    assert all(m["displayed"] == counts["limit"] for m in modes.values())
    return dict(
        **counts,
        tasks=total,
        limits=dict(sorted(Counter(str(c["limit"]) for c in cases).items())),
        modes=modes,
        paired={b + "-" + a: compare(cases, a, b) for a, b in COMPARISONS},
    )


def timing(rows):
    primary = [r for r in rows if r["phase"] == "primary"]
    warm = [r for r in primary if "startup_ms" not in r]
    first = [r for r in primary if "startup_ms" in r]
    repeats = [r for r in rows if r["phase"] == "repeat"]
    summary = {}
    for stage, batch in (
        ("primary", primary),
        ("first", first),
        ("warm", warm),
        ("repeat", repeats),
    ):
        samples = {}
        for field in ("wall_ms", "client_ms", "json_bytes", "prompt_bytes"):
            samples[field] = quantiles(r[field] for r in batch)
        samples["reader_ms"] = quantiles(r["counters"]["reader"]["wall_ms"] for r in batch)
        samples["history_reused"] = sum(
            r["counters"]["reader"]["history_reused"] > 0 for r in batch
        )
        if stage == "first":
            samples["startup_ms"] = quantiles(r["startup_ms"] for r in batch)
            samples["including_startup_ms"] = quantiles(
                r["startup_ms"] + r["wall_ms"] for r in batch
            )
        if batch and "timings" in batch[0]["counters"]:
            series = [r["counters"]["timings"] for r in batch]
            for field in (
                "search_ms",
                "ranking_ms",
                "parents_ms",
                "total_ms",
                "embedding_load_ms",
                "reranker_load_ms",
            ):
                samples[field] = quantiles(t[field] for t in series)
            for field in ("reused_worker", "embedding_reused", "reranker_reused"):
                samples[field] = sum(t[field] for t in series)
        summary[stage] = samples
    return summary


def score(selection, folder):
    assert selection["product"] == PRODUCT and selection["atlas"] == ATLAS
    projects = selection["projects"]
    assert 0 < len(projects) <= 3
    assert len({p["project"] for p in projects}) == len(projects)
    assert len({c["task_hash"] for p in projects for c in p["cases"]}) == COUNT * len(projects)
    timeline = []
    cases = []
    hashes = {}
    for slot, project in enumerate(projects):
        name = project["project"]
        path = folder / (name + ".json")
        evidence = read(path)
        hashes[name] = sha(path.read_bytes())
        identity = evidence["identity"]
        assert evidence["selection"] == stamp(project)
        assert identity["project"] == name and identity["slot"] == slot
        assert identity["queries_sha256"] == project["queries_sha256"]
        assert (
            identity["head"] == project["base"]
            and identity["revision"] == evidence["index"]["indexed_memory_revision"]
        )
        assert identity["snapshot"] == evidence["facts"]["snapshot"]
        assert evidence["facts"]["fact_hash"] == evidence["publication"]["facts_sha256"]
        catalog = set(identity["catalog"])
        assert (
            evidence["publication"]["files"] == evidence["index"]["documents"] == len(catalog)
        )
        labels = project["cases"]
        assert tuple(q["stratum"] for q in labels) == STRATA
        validate(
            identity,
            evidence["timing"],
            evidence["limits"],
            {c["id"]: c["task_hash"] for c in labels},
        )
        rows = {(r["id"], r["mode"], r["phase"]): r for r in evidence["timing"]}
        timeline.extend(evidence["timing"])
        cases.extend(
            dict(
                project=name,
                **analyze(q, rows, evidence["limits"][q["id"]], catalog, evidence["facts"]),
            )
            for q in labels
        )
    summary = summarize(cases)
    pairs = summary["paired"]
    p = {k: sign_test(v["wins"], v["losses_by_task"]) for k, v in pairs.items()}
    adjusted = holm(p)
    for key, comparison in pairs.items():
        observed = (
            len(projects) == 3
            and comparison["net"] > 0
            and comparison["top3_change"] >= 0
            and sum(delta > 0 for delta in comparison["project_net"].values()) >= 2
        )
        comparison.update(
            p=p[key],
            holm=adjusted[key],
            observed=observed,
            supported=observed and adjusted[key] <= 0.05,
        )
    groups = {}
    for field, keys in (
        ("project", [proj["project"] for proj in projects]),
        ("stratum", ["3-4", "5-8"]),
    ):
        groups[field] = {k: summarize([c for c in cases if c[field] == k]) for k in keys}
    return dict(
        selection_sha256=stamp(selection),
        evidence=hashes,
        overall=summary,
        groups=groups,
        timings={NAMES[m]: timing([r for r in timeline if r["mode"] == m]) for m in MODES},
        cases=cases,
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable verification")
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("selection", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = score(read(args.selection), args.evidence)
    write(args.output, result)
    print("cases", len(result["cases"]), "targets", result["overall"]["targets"])
    for letter, item in result["overall"]["modes"].items():
        print(
            letter,
            item["hits"],
            "of",
            item["displayed"],
            "precision",
            item["precision"],
            "coverage",
            item["coverage"],
        )
