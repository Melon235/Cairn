"""Verify real retrieval and paired inputs without ever opening a path judge."""

import argparse
import hashlib
import json
import math
import os
from collections import Counter
from pathlib import Path

MODES = ("lexical", "atlas-required")
ENDPOINTS = dict(zip(MODES, ("lexical", "rrf_bge"), strict=True))
ARMS = (
    "lexical",
    "sparse",
    "sparse_bge",
    "dense",
    "dense_bge",
    "rrf",
    "rrf_bge",
    "rrf_order",
    "before_reserve_local",
    "before_reserve_bge",
)
POOLS = ("bm25", "dense", "rrf")
LISTS = ("visible", "parents", "offered", "locator", "shared", "binding", "bridges")
BLOCK = ("5-8", "3-4", "2", "3-4", "5-8")


def raw(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def stamp(value):
    return sha(raw(value))


def token(project, path):
    return stamp([project, path])[:16]


def read(folder, name):
    return json.loads((folder / name).read_bytes())


def lines(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def write(path, value):
    with path.open("xb") as out:
        out.write(
            json.dumps(
                value, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False
            ).encode()
            + b"\n"
        )


def expected(ids, width):
    for pos, mode in enumerate(MODES):
        yield ids[0], mode, "direct", pos, None, None
    for b, offset in enumerate(range(0, len(ids), width)):
        for repeat, phase in enumerate(("primary", "repeat")):
            for i, case in enumerate(ids[offset : offset + width], offset):
                order = MODES[::-1] if (i + repeat) % 2 else MODES
                for pos, mode in enumerate(order):
                    yield case, mode, phase, pos, b, 1 + i - offset + repeat * width


def validate_control(control, catalog):
    assert set(control["arms"]) == set(ARMS)
    assert set(control["pools"]) == set(POOLS)
    pools = control["pools"]
    for names in pools.values():
        assert len(names) <= 20 and set(names) <= catalog
    assert pools["dense"] and pools["rrf"]
    assert set(pools["rrf"]) <= set(pools["bm25"]) | set(pools["dense"])
    for name, arm in control["arms"].items():
        assert all(set(arm[key]) <= catalog for key in LISTS)
        assert (
            set(arm["shared"])
            <= set(arm["locator"])
            <= set(arm["visible"])
            <= set(arm["offered"])
        )
        assert set(arm["binding"]) <= set(arm["visible"])
        assert 0 < arm["bytes"] <= 3800 and len(arm["visible"]) == len(set(arm["visible"])) <= 8
        assert len(arm["offered"]) == len(set(arm["offered"])) <= 14
        assert len(arm["parents"]) == len(arm["flow"]) <= 5
        pool = (
            "bm25"
            if name.startswith("sparse")
            else "dense"
            if name.startswith("dense")
            else "rrf"
        )
        if name in ("lexical", "before_reserve_local"):
            assert not arm["parents"]
        elif pool == "rrf":
            assert set(arm["parents"]) <= set(pools["dense"]) | set(pools["bm25"])
        else:
            assert set(arm["parents"]) <= set(pools[pool])
        if name.endswith("_bge") and arm["flow"]:
            assert arm["flow"][0]["signal"] != "UNSCORED"
        else:
            assert all(p["signal"] == "UNSCORED" for p in arm["flow"])
    arms = control["arms"]
    assert (
        arms["rrf_order"]["parents"]
        == arms["rrf_bge"]["parents"]
        == arms["before_reserve_bge"]["parents"]
    )
    assert set(control["branch_ms"]) == {"bm25_ms", "vector_ms", "bge_ms", "embed_ms"}
    assert all(v >= 0 and math.isfinite(v) for v in control["branch_ms"].values())


def validate(cases, schedule, controls, catalog, width):
    ids = [r["id"] for r in cases]
    hashes = {r["id"]: r["task_hash"] for r in cases}
    assert len(hashes) == len(set(hashes.values())) == len(ids)
    assert [c["id"] for c in controls] == ids
    by_id = {row["id"]: row for row in controls}
    for c in controls:
        assert c["task_hash"] == hashes[c["id"]]
        validate_control(c, catalog)
    direct = Counter()
    earlier = {}
    for step, row in zip(expected(ids, width), schedule, strict=True):
        case, mode, phase, pos, block, order = step
        assert [row[k] for k in ("id", "mode", "phase", "position", "block")] == list(step[:5])
        assert row["task_hash"] == hashes[case]
        assert all(
            math.isfinite(row[k]) and row[k] > 0
            for k in ("wall_ms", "client_ms", "prompt_bytes", "json_bytes")
        )
        assert row["prompt_bytes"] >= row["json_bytes"] and row["json_bytes"] <= 3800
        assert (
            set(row["visible"]) <= catalog
            and len(row["visible"]) == len(set(row["visible"])) <= 8
        )
        assert row["stable"] is (
            earlier.setdefault((case, mode), row["view_sha256"]) == row["view_sha256"]
        )
        s = row["counters"]
        assert (
            s["requested"] == mode
            and s["reasons"] == []
            and 0 < s["task_bytes"] == s["query_bytes"]
        )
        if order is None:
            assert "reader" not in s
            direct[mode] += 1
        else:
            assert s["reader"]["ordinal"] == order
            assert ("startup_ms" in row) == (order == 1)
            assert s["reader"].get("gpu_idle_seconds", 0) == (0 if mode == "lexical" else 30)
        if mode == "lexical":
            assert (
                row["ranking"] == "LOCAL_BM25"
                and s["ordering"] == "NONE"
                and "timings" not in s
            )
            assert not s["current"] and s["parents"] == 0
        else:
            assert row["ranking"] == "ATLAS_BGE+LOCAL_BM25"
            assert (
                s["current"]
                and s["dense_hits"] > 0
                and s["ordering"] == "RERANKER"
                and s["scored"] > 0
            )
            assert s["parents"] == len(s["parent_flow"]) == len(s["parent_channels"])
            if order is not None:
                t = s["timings"]
                assert s["reader"]["keep_models"] and t["gpu_resident"]
                assert t["reused_worker"] == t["embedding_reused"] == t["reranker_reused"]
                if order == 1:
                    assert not t["reused_worker"]
        if phase == "primary":
            control = by_id[case]
            arm = control["arms"][ENDPOINTS[mode]]
            assert row["visible"] == arm["visible"] and row["locators"] == arm["locator"]
            assert (
                row["view_sha256"] == arm["view_sha256"] and row["json_bytes"] == arm["bytes"]
            )
            assert s["parent_flow"] == arm["flow"]
            if mode == "atlas-required":
                assert s["dense_hits"] == len(control["pools"]["dense"])
                assert s["bm25_hits"] == len(control["pools"]["bm25"])
    assert direct == Counter(MODES)


def audit(folder, run="run"):
    header = read(folder, "freeze.json")
    cases = read(folder, "queries.json")
    assert header["queries_sha256"] == sha((folder / "queries.json").read_bytes())
    assert all(r["task_hash"] == stamp(r["task"]) for r in cases)
    data = folder / run
    identity = read(data, "identity.json")
    width = 8 if header["project"] == "fixture" else 5
    assert len(cases) == (8 if width == 8 else 10)
    assert identity["project"] == header["project"] and identity["head"] == header["base"]
    assert identity["queries_sha256"] == header["queries_sha256"]
    assert identity["width"] == width and identity["gpu_idle_seconds"] == 30
    schedule = lines(data / "timing.jsonl")
    controls = lines(folder / "controls.jsonl")
    assert read(data, "complete") == {"rows": len(schedule)} and len(schedule) == 2 + 4 * len(
        cases
    )
    assert all(
        r["head"] == identity["head"] and r["revision"] == identity["revision"]
        for r in schedule + controls
    )
    assert all(
        r["counters"]["task_bytes"] == len(c["task"].encode())
        for r in schedule
        for c in cases
        if r["id"] == c["id"]
    )
    catalog = set(identity["catalog"])
    assert len(catalog) == len(identity["catalog"])
    validate(cases, schedule, controls, catalog, width)
    return identity, schedule, controls


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    p.add_argument("--run", choices=("run", "gpu"), default="run")
    args = p.parse_args()
    identity, rows, controls = audit(args.folder, args.run)
    print("verified", identity["project"], len(rows), len(controls), len(identity["catalog"]))
