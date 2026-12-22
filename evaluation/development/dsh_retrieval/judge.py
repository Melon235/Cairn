"""Join only finished, frozen retrievals to path labels. No project runtime or credentials."""

import argparse
import hashlib
import json
import math
import statistics
from pathlib import Path

MODES = ("lexical", "atlas-required")
ARMS = ("sparse", "sparse_bge", "rrf", "rrf_bge")
PAIRS = {
    "vector_without_bge": ("sparse", "rrf"),
    "vector_with_bge": ("sparse_bge", "rrf_bge"),
    "bge_without_vector": ("sparse", "sparse_bge"),
    "bge_with_vector": ("rrf", "rrf_bge"),
}


def unique(names):
    return list(dict.fromkeys(names))


def quality(names, expected, reachable):
    names = unique(names)
    gold = set(expected)
    possible = gold.intersection(reachable)
    assert gold and len(gold) == len(expected)
    assert set(names) <= set(reachable)

    def hits(items):
        return len(gold.intersection(items))

    return dict(
        targets=len(gold),
        reachable=len(possible),
        returned=len(names),
        returned3=len(names[:3]),
        correct1=hits(names[:1]),
        correct3=hits(names[:3]),
        correct=hits(names),
        any=int(bool(hits(names))),
        complete=int(hits(names) == len(gold)),
        all_reachable=int(bool(possible) and hits(names) == len(possible)),
    )


def ratio(value, total):
    return round(value / total, 6) if total else None


def summary(rows):
    assert rows
    totals = {key: sum(row[key] for row in rows) for key in rows[0]}
    n = len(rows)
    return dict(
        cases=n,
        **totals,
        accuracy1=ratio(totals["correct1"], n),
        precision3=ratio(totals["correct3"], 3 * n),
        returned_precision3=ratio(totals["correct3"], totals["returned3"]),
        precision=ratio(totals["correct"], totals["returned"]),
        coverage3=ratio(totals["correct3"], totals["targets"]),
        coverage=ratio(totals["correct"], totals["targets"]),
        reachable_coverage=ratio(totals["correct"], totals["reachable"]),
        macro_coverage=round(
            statistics.mean(row["correct"] / row["targets"] for row in rows), 6
        ),
    )


def change(before, after):
    """Net differences and per-question direction at equal cutoffs."""
    assert len(before) == len(after) and before
    result = {}
    for field in ("correct1", "correct3", "correct"):
        delta = [b[field] - a[field] for a, b in zip(before, after, strict=True)]
        win = sum(d > 0 for d in delta)
        loss = sum(d < 0 for d in delta)
        result[field] = dict(win=win, tie=len(delta) - win - loss, loss=loss, net=sum(delta))
    return result


def dist(values):
    if not values:
        return None
    return dict(
        n=len(values),
        total=round(sum(values), 3),
        median=round(statistics.median(values), 3),
        p95=sorted(values)[math.ceil(0.95 * len(values)) - 1],
    )


def latency(rows):
    repeats = [r for r in rows if r["phase"] == "repeat"]
    worker = [r["counters"]["timings"] for r in repeats if "timings" in r["counters"]]
    return dict(
        direct_ms=dist([r["wall_ms"] for r in rows if r["phase"] == "direct"]),
        startup_ms=dist([r["startup_ms"] for r in rows if "startup_ms" in r]),
        first_call_ms=dist([r["wall_ms"] for r in rows if "startup_ms" in r]),
        primary_ms=dist([r["wall_ms"] for r in rows if r["phase"] == "primary"]),
        repeat_ms=dist([r["wall_ms"] for r in repeats]),
        repeat_client_ms=dist([r["client_ms"] for r in repeats]),
        repeat_server_ms=dist([r["counters"]["reader"]["wall_ms"] for r in repeats]),
        repeat_history_files=dist([r["counters"]["reader"]["history_reused"] for r in repeats]),
        repeat_worker_ms={
            k: dist([r[k] for r in worker])
            for k in (
                "embedding_load_ms",
                "reranker_load_ms",
                "search_ms",
                "ranking_ms",
                "parents_ms",
                "worker_ms",
                "total_ms",
            )
        }
        if worker
        else None,
        repeat_reuse={
            k: sum(int(r[k]) for r in worker)
            for k in ("reused_worker", "embedding_reused", "reranker_reused")
        }
        if worker
        else None,
        unstable=sum(not r["stable"] for r in rows),
    )


def read_jsonl(path):
    return [json.loads(b) for b in path.read_bytes().splitlines()]


def project(folder):
    cfg = json.loads((folder / "freeze.json").read_bytes())
    label_bytes = (folder / "judge.json").read_bytes()
    assert hashlib.sha256(label_bytes).hexdigest() == cfg["judge_sha256"]
    gold = json.loads(label_bytes)
    result = folder / "run"
    identity = json.loads((result / "identity.json").read_bytes())
    assert (
        identity["head"] == cfg["base"] and identity["queries_sha256"] == cfg["queries_sha256"]
    )
    timeline = read_jsonl(result / "timing.jsonl")
    assert (
        len(timeline)
        == 2 + 4 * len(gold)
        == json.loads((result / "complete").read_bytes())["rows"]
    )
    assert len({(r["id"], r["mode"], r["phase"]) for r in timeline}) == len(timeline)
    diag = read_jsonl(folder / "controls.jsonl")
    assert len(diag) == len(gold) and [r["id"] for r in diag] == [r["id"] for r in gold]
    reachable = set(identity["catalog"])
    cases = []
    for i, (label, control) in enumerate(zip(gold, diag, strict=True)):
        name = label["id"]
        assert control["task_hash"] == label["task_hash"] and control["head"] == cfg["base"]
        assert control["revision"] == identity["revision"]
        expected = label["expected"]
        assert not set(label["absent"]) & reachable
        assert all(set(paths) <= reachable for paths in control["pools"].values())
        pools = {k: sorted(set(v) & set(expected)) for k, v in control["pools"].items()}
        dense_extra = set(pools["dense"]) - set(pools["bm25"])
        data = dict(
            id=name,
            pr=label["pr"],
            project=cfg["project"],
            expected=expected,
            absent=label["absent"],
            unindexed=sorted(set(expected) - reachable),
            arms={},
            pool_correct=pools,
            dense_extra=sorted(dense_extra),
            matched=True,
            controls={},
        )
        for mode in MODES:
            by_phase = {
                r["phase"]: r for r in timeline if r["id"] == name and r["mode"] == mode
            }
            assert set(by_phase) == (
                {"primary", "repeat", "direct"} if i == 0 else {"primary", "repeat"}
            )
            for phase, r in by_phase.items():
                assert r["task_hash"] == label["task_hash"] and r["head"] == cfg["base"]
                assert r["revision"] == identity["revision"]
                assert r["counters"]["requested"] == mode and not r["counters"]["reasons"]
                assert len(unique(r["visible"])) == len(r["visible"])
                assert set(r["visible"]) <= reachable and r["json_bytes"] <= 3800
                if phase != "direct":
                    repeat = phase == "repeat"
                    assert r["position"] == (i + int(repeat) + MODES.index(mode)) % 2
                    assert r["counters"]["reader"]["ordinal"] == 1 + i + len(gold) * int(repeat)
                if mode == "atlas-required":
                    assert r["ranking"] == "ATLAS_BGE+LOCAL_BM25" and r["counters"]["current"]
                    assert r["counters"]["dense_hits"] and r["counters"]["scored"]
                else:
                    assert r["ranking"] == "LOCAL_BM25" and not r["counters"]["parents"]
                assert r["stable"] == (
                    r["view_sha256"]
                    == by_phase.get("direct", by_phase["primary"])["view_sha256"]
                )
            row = by_phase["primary"]
            replay = control["arms"]["lexical" if mode == "lexical" else "rrf_bge"]
            data["matched"] &= (
                row["view_sha256"] == replay["view_sha256"]
                and row["visible"] == replay["visible"]
            )
            data["arms"][mode] = dict(
                quality=quality(row["visible"], expected, reachable),
                visible=row["visible"],
                prompt_bytes=row["prompt_bytes"],
                json_bytes=row["json_bytes"],
                primary_ms=row["wall_ms"],
                repeat_ms=by_phase["repeat"]["wall_ms"],
                locators=row["locators"],
                call_sites=row["call_sites"],
                admitted=row["counters"]["admitted"],
            )
        a, b = (data["arms"][mode]["visible"] for mode in MODES)
        data["gained"] = sorted((set(b) - set(a)) & set(expected))
        data["lost"] = sorted((set(a) - set(b)) & set(expected))
        data["new_dense_only_visible"] = sorted(dense_extra.intersection(data["gained"]))
        for layer in ("parents", "visible"):
            data["controls"][layer] = {
                arm: quality(control["arms"][arm][layer], expected, reachable) for arm in ARMS
            }
        cases.append(data)
    return cases, timeline


def aggregate(cases, timeline):
    assert cases and len({r["id"] for r in cases}) == len(cases)
    measures = {}
    out = {}
    for mode in MODES:
        rows = [c["arms"][mode] for c in cases]
        measures[mode] = [r["quality"] for r in rows]
        out[mode] = dict(
            **summary(measures[mode]),
            latency=latency([r for r in timeline if r["mode"] == mode]),
            prompt_bytes=dist([r["prompt_bytes"] for r in rows]),
            json_bytes=dist([r["json_bytes"] for r in rows]),
        )
    out["paired"] = change(*(measures[m] for m in MODES))
    out["paired"]["gained"] = sum(len(c["gained"]) for c in cases)
    out["paired"]["lost"] = sum(len(c["lost"]) for c in cases)
    out["unmatched"] = [c["id"] for c in cases if not c["matched"]]
    # Never silently subset the questions to make the intervention explain the product.
    if not out["unmatched"]:
        out["pools"] = {
            k: sum(len(c["pool_correct"][k]) for c in cases) for k in ("bm25", "dense", "rrf")
        }
        out["pools"].update(
            dense_extra=sum(len(c["dense_extra"]) for c in cases),
            new_dense_only_visible=sum(len(c["new_dense_only_visible"]) for c in cases),
        )
        for layer in ("parents", "visible"):
            controls = {arm: [c["controls"][layer][arm] for c in cases] for arm in ARMS}
            out[layer] = {arm: summary(rows) for arm, rows in controls.items()}
            out[layer]["effects"] = {
                name: change(controls[a], controls[b]) for name, (a, b) in PAIRS.items()
            }
    return out


def main():
    if not __debug__:
        raise RuntimeError("Enable verification")
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("projects", nargs="+", type=Path)
    args = parser.parse_args()
    cases, timeline, projects = [], [], {}
    for folder in args.projects:
        rows, events = project(folder)
        projects[rows[0]["project"]] = aggregate(rows, events)
        cases.extend(rows)
        timeline.extend(events)
    report = dict(overall=aggregate(cases, timeline), projects=projects, cases=cases)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
        handle.write("\n")


if __name__ == "__main__":
    main()
