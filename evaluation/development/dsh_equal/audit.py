"""Independent standard-library checks of the blinded reader outputs, before any scoring."""

import argparse
import hashlib
import json
import math
import os
import re
from pathlib import Path

MODES = ("lexical", "vector", "atlas-required")
NAMES = dict(zip(MODES, ("L", "V", "H"), strict=True))
ORDERS = dict(zip(MODES, ("NONE", "DENSE", "RERANKER"), strict=True))
RANKINGS = dict(
    zip(MODES, ("LOCAL_BM25", "ATLAS_DENSE+LOCAL_BM25", "ATLAS_BGE+LOCAL_BM25"), strict=True)
)
WIDTH = 4
COUNT = 12
CAP = 6
STRATA = ("5-8", "3-4", "3-4", "5-8", "3-4", "5-8", "5-8", "3-4", "5-8", "3-4", "3-4", "5-8")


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


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    with path.open("xb") as out:
        out.write(
            json.dumps(
                value, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False
            ).encode()
            + b"\n"
        )


def schedule(ids, slot):
    # Deliberately reconstruct this independently of the runner.
    assert slot in (0, 1, 2) and len(ids) == len(set(ids)) == COUNT
    for block in (-1, 0, 1, 2):
        batch = ids if block < 0 else ids[block * WIDTH : (block + 1) * WIDTH]
        phases = ("size",) if block < 0 else ("primary", "repeat")
        for pos in range(3):
            index = (slot + max(block, 0) + pos) % 3
            mode = MODES[2 - index if slot == 1 else index]
            for rep, phase in enumerate(phases):
                for offset, name in enumerate(batch):
                    yield name, mode, phase, block, pos, 1 + offset + rep * WIDTH


def check_counters(row, cap, ordinal):
    s = row["counters"]
    mode = row["mode"]
    assert s["requested"] == mode and s["entry_limit"] == cap
    assert s["ordering"] == ORDERS[mode] and row["ranking"] == RANKINGS[mode]
    assert not s["reasons"] and 0 < s["task_bytes"] == s["query_bytes"]
    assert 0 <= s["admitted"] <= s["parents"] <= 5
    assert len(s["parent_channels"]) == len(s["parent_flow"]) == s["parents"]
    scores = s["parent_channels"]
    assert sum(c["reranked"] for c in scores) == s["scored"]
    assert sum(c["dense"] for c in scores) <= s["dense_hits"] <= 20
    assert sum(c["bm25"] for c in scores) <= s["bm25_hits"] <= 20
    reader = s["reader"]
    assert reader["ordinal"] == ordinal and 0 <= reader["history_reused"] <= 4096
    assert ordinal > 1 or reader["history_reused"] == 0
    assert reader["keep_models"] is s["current"] is (mode != "lexical")
    assert len(s["lexical_protection"]) <= CAP
    seen = set()
    for guard in s["lexical_protection"]:
        assert guard["reason"] in ("PATH", "SYMBOL") and set(guard) == {"reason", "position"}
        n = guard["position"]
        assert type(n) is int and 0 <= n <= len(row["files"])
        if n:
            assert n not in seen
            seen.add(n)
    if mode == "lexical":
        assert not any(s[k] for k in ("bm25_hits", "dense_hits", "parents", "scored"))
        assert "timings" not in s and "gpu_idle_seconds" not in reader
        return
    timing = s["timings"]
    assert s["dense_hits"] > 0 and s["parents"] > 0
    assert reader["gpu_idle_seconds"] == 30 and timing["gpu_resident"]
    for k in (
        "embedding_load_ms",
        "reranker_load_ms",
        "search_ms",
        "ranking_ms",
        "parents_ms",
        "worker_ms",
        "total_ms",
    ):
        assert type(timing[k]) is int and timing[k] >= 0
    assert ordinal > 1 or not timing["reused_worker"]
    assert timing["reused_worker"] or not (
        timing["embedding_reused"] or timing["reranker_reused"]
    )
    if mode == "vector":
        assert not (
            s["scored"]
            or s["bm25_hits"]
            or timing["reranker_load_ms"]
            or timing["reranker_reused"]
        )
        assert all(x["dense"] and not x["bm25"] and not x["reranked"] for x in scores)
        assert all(x["signal"] == "UNSCORED" for x in s["parent_flow"])
    else:
        assert 0 < s["scored"] <= s["parents"]


def check_files(row, catalog, cap, versions):
    files = row["files"]
    paths = {item["path"] for item in files}
    assert len(files) == len(paths) <= cap and paths <= catalog
    stats = row["counters"]
    ranks = {}
    for n, item in enumerate(files, 1):
        path = item["path"]
        assert re.fullmatch("[a-f0-9]{64}", item["version"]) and item[
            "version"
        ] == versions.setdefault(path, item["version"])
        assert re.fullmatch("[a-f0-9]{64}", item["text_sha256"]) and item["text_sha256"] != sha(
            b""
        )
        if item["shared"] is not None:
            assert item["locator"] and item["shared"] in {f"E{i}" for i in range(1, n)}
        if (rank := item["rank"]) is not None:
            assert 1 <= rank <= stats["parents"] and rank not in ranks
            ranks[rank] = (
                "SHARED" if item["shared"] else "LOCATOR" if item["locator"] else "VISIBLE"
            )
    assert len(ranks) == stats["admitted"]
    visible = {
        n: c["state"]
        for n, c in enumerate(stats["parent_flow"], 1)
        if c["state"] in ("LOCATOR", "SHARED", "VISIBLE")
    }
    assert visible == ranks
    assert 0 < row["json_bytes"] <= 3800 and 0 <= row["prompt_bytes"] <= 4096
    assert row["prompt_bytes"] >= row["characters"]
    if files or row["prompt_bytes"]:
        assert row["prompt_bytes"] > row["json_bytes"]
    assert re.fullmatch("[a-f0-9]{64}", row["view_sha256"]) and re.fullmatch(
        "[a-f0-9]{64}", row["prompt_sha256"]
    )


def validate(identity, timeline, limits, task_hashes):
    assert len(timeline) == COUNT * 9 and identity["width"] == WIDTH
    assert (
        identity["max_entries"],
        identity["memory_bytes"],
        identity["prompt_limit"],
        identity["gpu_idle_seconds"],
    ) == (CAP, 3800, 4096, 30)
    ids = [f"{identity['project']}-{n:02d}" for n in range(1, COUNT + 1)]
    assert set(ids) == set(limits) == set(task_hashes)
    catalog = set(identity["catalog"])
    assert len(catalog) == len(identity["catalog"]) and catalog
    capacities = {i: {} for i in ids}
    lengths, versions = {}, {}
    for row, expected in zip(timeline, schedule(ids, identity["slot"]), strict=True):
        task, mode, phase, block, position, ordinal = expected
        assert (
            tuple(row[k] for k in ("id", "mode", "phase", "block", "position")) == expected[:5]
        )
        assert row["task_hash"] == task_hashes[task]
        assert all(row[k] == identity[k] for k in ("head", "revision", "snapshot"))
        assert ("startup_ms" in row) == (ordinal == 1)
        for cost in (
            row["wall_ms"],
            row["client_ms"],
            row["counters"]["reader"]["wall_ms"],
            row.get("startup_ms", 0),
        ):
            assert math.isfinite(cost) and cost >= 0
        assert row["wall_ms"] + 0.01 >= row["client_ms"]
        length = row["counters"]["task_bytes"]
        assert length == lengths.setdefault(task, length)
        cap = CAP if phase == "size" else limits[task]
        check_counters(row, cap, ordinal)
        check_files(row, catalog, cap, versions)
        if phase == "size":
            capacities[task][mode] = len(row["files"])
        else:
            assert len(capacities[task]) == 3 and min(capacities[task].values()) == cap
            assert len(row["files"]) == cap, "different displayed entry counts"
    return capacities


def audit(folder):
    run = folder / "run"
    identity = read(run / "identity.json")
    timeline = [json.loads(s) for s in (run / "timing.jsonl").read_bytes().splitlines()]
    limits = read(run / "limits.json")
    header = read(folder / "freeze.json")
    tasks = read(folder / "queries.json")
    assert header["queries_sha256"] == identity["queries_sha256"] == stamp(tasks)
    assert (
        identity["head"] == header["base"]
        and folder.name == identity["project"] == header["project"]
    )
    assert read(run / "complete") == {"rows": len(timeline)}
    hashes = {t["id"]: stamp(t["task"]) for t in tasks}
    assert hashes == {t["id"]: t["task_hash"] for t in tasks}
    lengths = {t["id"]: len(t["task"].encode()) for t in tasks}
    assert all(lengths[r["id"]] == r["counters"]["query_bytes"] for r in timeline)
    validate(identity, timeline, limits, hashes)
    print(
        identity["project"],
        len(timeline),
        "requests verified",
        sum(limits.values()),
        "matched entries per mode",
    )
    return identity, timeline, limits


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable verification")
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("folders", nargs="+", type=Path)
    for path in parser.parse_args().folders:
        audit(path)
