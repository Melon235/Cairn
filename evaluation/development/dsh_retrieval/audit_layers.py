"""Exploratory splits of the frozen evidence. No model or reranking, no label edits."""

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import check_results  # noqa: E402
import judge  # noqa: E402


def by_width(cases):
    groups = {}
    for name, broad in (("two", False), ("three_to_eight", True)):
        subset = [c for c in cases if (len(c["expected"]) > 2) == broad]
        rows = {}
        for arm in judge.MODES + judge.ARMS:
            metrics = [
                c["arms"][arm]["quality"]
                if arm in judge.MODES
                else c["controls"]["visible"][arm]
                for c in subset
            ]
            counts = judge.summary(metrics)
            rows[arm] = {
                k: counts[k]
                for k in (
                    "cases",
                    "targets",
                    "reachable",
                    "correct1",
                    "correct3",
                    "correct",
                    "complete",
                )
            }
            if arm in judge.MODES:
                rows[arm]["prompt_bytes"] = sum(c["arms"][arm]["prompt_bytes"] for c in subset)
        groups[name] = rows
    return groups


def stages(cases, controls):
    """Keep (task, path) distinct, and local hits separate from Atlas parents."""
    pools = Counter()
    losses = Counter()
    changes = {name: {"gained": [], "lost": []} for name in judge.PAIRS}
    for case, ctrl in zip(cases, controls, strict=True):
        assert case["id"] == ctrl["id"] and case["matched"]
        labels = set(case["expected"])
        bm25, dense, rrf = (set(ctrl["pools"][k]) & labels for k in ("bm25", "dense", "rrf"))
        visible = {k: set(ctrl["arms"][k]["visible"]) & labels for k in judge.ARMS}
        parents = set(ctrl["arms"]["rrf_bge"]["parents"]) & labels
        final = visible["rrf_bge"]
        assert final == labels & set(case["arms"]["atlas-required"]["visible"])
        unindexed = set(case["unindexed"])
        assert not unindexed & (bm25 | dense | rrf | parents | final)
        pools.update(
            {
                "shared": len(bm25 & dense),
                "dense_only": len(dense - bm25),
                "bm25_only": len(bm25 - dense),
                "union": len(bm25 | dense),
                "rrf": len(rrf),
                "rrf_drops": len((bm25 | dense) - rrf),
                "dense_only_parents": len((dense - bm25) & parents),
                "dense_only_visible": len((dense - bm25) & final),
                "parents": len(parents),
                "parents_visible": len(parents & final),
                "local_outside_parents": len(final - parents),
            }
        )
        for path in labels - final:
            if path in unindexed:
                losses["not_indexed"] += 1
            elif path in parents:
                losses["parent_not_visible"] += 1
            elif path in rrf:
                losses["rrf_not_parent"] += 1
            else:
                losses["outside_rrf"] += 1
        for name, (before, after) in judge.PAIRS.items():
            for outcome, diff in (
                ("gained", visible[after] - visible[before]),
                ("lost", visible[before] - visible[after]),
            ):
                changes[name][outcome].extend([case["id"], path] for path in sorted(diff))
    return dict(pools=pools, missed=losses, file_changes=changes)


def runtime(rows):
    stats = {}
    for mode in judge.MODES:
        events = [r for r in rows if r["mode"] == mode]
        primary = [r for r in events if r["phase"] == "primary"]
        hot = [r for r in primary if "startup_ms" not in r]
        repeat = [r for r in events if r["phase"] == "repeat"]
        first_ids = {r["id"] for r in events if r["phase"] == "direct"}
        assert len(hot) == 15 and len(first_ids) == 3
        stats[mode] = {
            "noninitial_primary_ms": judge.dist([r["wall_ms"] for r in hot]),
            "repeat_first_ms": judge.dist(
                [r["wall_ms"] for r in repeat if r["id"] in first_ids]
            ),
            "reused_history": dict(
                Counter(r["counters"]["reader"]["history_reused"] for r in hot + repeat)
            ),
            "primary": {
                k: sum(r["counters"][k] for r in primary)
                for k in ("dense_hits", "bm25_hits", "scored", "parents", "admitted")
            },
            "partial": sum(r["partial"] for r in primary),
            "locators": sum(len(r["locators"]) for r in primary),
            "call_sites": sum(len(r["call_sites"]) for r in primary),
        }
        if mode == "atlas-required":
            stats[mode]["reuse"] = {
                k: sum(r["counters"]["timings"][k] for r in hot + repeat)
                for k in ("reused_worker", "embedding_reused", "reranker_reused")
            }
    return stats


def audit():
    report = check_results.recompute()
    assert report == json.loads((ROOT / "results.json").read_bytes())
    folders = [ROOT / "evidence" / name for name in check_results.PROJECTS]
    rows = [r for folder in folders for r in judge.read_jsonl(folder / "run/timing.jsonl")]
    controls = [r for folder in folders for r in judge.read_jsonl(folder / "controls.jsonl")]
    cases = report["cases"]
    diff = [
        c["arms"]["atlas-required"]["prompt_bytes"] - c["arms"]["lexical"]["prompt_bytes"]
        for c in cases
    ]
    summary = stages(cases, controls)
    summary.update(
        by_target_count=by_width(cases),
        timing_and_reuse=runtime(rows),
        more_bytes=sum(d > 0 for d in diff),
        fewer_bytes=sum(d < 0 for d in diff),
        byte_delta=sum(diff),
    )
    return summary


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    print(json.dumps(audit(), sort_keys=True, indent=2))
