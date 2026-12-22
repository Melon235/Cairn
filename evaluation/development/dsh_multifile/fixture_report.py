"""Summarize the synthetic latency check. Never mix the fixture into PR scores."""

import argparse
import hashlib
import json
from pathlib import Path
from statistics import median


def compute(root):
    result = {}
    expected = None
    views = {}
    for label in ("baseline", "cpu", "gpu"):
        folder = root / label
        identity = json.loads((folder / "identity.json").read_bytes())
        group = {
            k: identity[k]
            for k in ("head", "revision", "fingerprint", "catalog", "queries_sha256")
        }
        assert len(group["catalog"]) == 96
        expected = expected or group
        assert group == expected
        raw = (folder / "timing.jsonl").read_bytes()
        entries = [json.loads(row) for row in raw.splitlines()]
        assert len(entries) == json.loads((folder / "complete").read_bytes())["rows"] == 34
        result[label] = {"timing_sha256": hashlib.sha256(raw).hexdigest()}
        views[label] = []
        for mode in ("lexical", "atlas-required"):
            rows = [row for row in entries if row["mode"] == mode]
            assert [r["phase"] for r in rows] == ["direct"] + ["primary"] * 8 + ["repeat"] * 8
            assert all(r["stable"] and not r["counters"]["reasons"] for r in rows)
            assert [r["id"] for r in rows[1:9]] == [r["id"] for r in rows[9:]]
            views[label].extend(
                (r["id"], r["task_hash"], r["view_sha256"], r["prompt_bytes"]) for r in rows
            )
            hot = rows[2:]
            metrics = {
                "direct_ms": rows[0]["wall_ms"],
                "first_ms": rows[1]["wall_ms"],
                "subsequent_ms": median(r["wall_ms"] for r in hot),
                "unrepeated_ms": median(r["wall_ms"] for r in rows[2:9]),
                "repeat_ms": median(r["wall_ms"] for r in rows[9:]),
                "primary_prompt_bytes": sum(r["prompt_bytes"] for r in rows[1:9]),
                "primary_visible": sum(len(r["visible"]) for r in rows[1:9]),
            }
            if mode == "atlas-required":
                times = [r["counters"]["timings"] for r in hot]
                assert all(
                    t["embedding_reused"]
                    and t["reranker_reused"]
                    and t["reused_worker"]
                    and t.get("gpu_resident", False) is (label == "gpu")
                    for t in times
                )
                assert all(
                    r["counters"]["ordering"] == "RERANKER" and r["counters"]["current"]
                    for r in rows
                )
                metrics["hot_medians_ms"] = {
                    k: median(t[k] for t in times) for k in times[0] if k.endswith("_ms")
                }
            result[label][mode] = metrics
    assert views["cpu"] == views["gpu"] and views["baseline"][:17] == views["cpu"][:17]
    return result


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    print(json.dumps(compute(parser.parse_args().folder), sort_keys=True, indent=2))
