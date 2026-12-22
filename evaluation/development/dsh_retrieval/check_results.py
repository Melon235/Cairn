"""Recompute the frozen path judge from the redacted evidence, offline and without Cairn."""

import hashlib
import json
import math
import sys
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import judge  # noqa: E402

SELECTION = "1bf5de0906815f8bf32b8c2e8256fb4884ba84f96a640c037ec2e301540ab056"
PROJECTS = ("pytest", "matplotlib", "sklearn")
FILES = ("controls.jsonl", "run/identity.json", "run/timing.jsonl", "run/complete")


def encoded(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def check_timing(rows, labels):
    """Check order, cold/warm boundaries and display hashes without trusting summaries."""
    first, *rest = labels
    order = [(first, "direct", judge.MODES)]
    for run, phase in enumerate(("primary", "repeat")):
        for i, label in enumerate([first, *rest]):
            order.append((label, phase, judge.MODES[::-1] if (i + run) % 2 else judge.MODES))
    seen, task_sizes = {}, {}
    it = iter(rows)
    for label, phase, modes in order:
        for position, mode in enumerate(modes):
            row = next(it)
            key = label["id"], mode
            assert (row["id"], row["mode"]) == key
            assert row["phase"] == phase and row["position"] == position
            assert row["task_hash"] == label["task_hash"]
            assert row["stable"] is (
                seen.setdefault(key, row["view_sha256"]) == row["view_sha256"]
            )
            assert not (set(row["locators"]) | set(row["call_sites"])) - set(row["visible"])
            assert 0 <= row["characters"] <= row["prompt_bytes"]
            assert 0 < row["json_bytes"] <= 3800
            assert 0 <= row["client_ms"] <= row["wall_ms"] and math.isfinite(row["wall_ms"])
            stats = row["counters"]
            assert (
                0
                < stats["task_bytes"]
                == stats["query_bytes"]
                == task_sizes.setdefault(row["id"], stats["task_bytes"])
            )
            assert stats["requested"] == mode and not stats["reasons"]
            hybrid = mode == "atlas-required"
            assert stats["ordering"] == ("RERANKER" if hybrid else "NONE")
            assert 0 <= stats["admitted"] <= stats["parents"] == len(stats["parent_channels"])
            assert ("reader" in stats) == (phase != "direct")
            assert ("timings" in stats) == (hybrid and phase != "direct")
            if phase != "direct":
                reader = stats["reader"]
                assert reader["keep_models"] is hybrid
                assert ("startup_ms" in row) == (reader["ordinal"] == 1)
                assert reader["ordinal"] >= 1 and reader["history_reused"] >= 0
            if hybrid:
                assert stats["current"] and 0 < stats["dense_hits"] <= 20
                assert 0 <= stats["bm25_hits"] <= 20
                assert 0 < stats["scored"] <= stats["parents"] <= 5
            else:
                assert stats["dense_hits"] == stats["bm25_hits"] == stats["scored"] == 0
    assert next(it, None) is None


def check_inputs(part, meta, folder):
    cfg, targets = part["freeze"], part["judge"]
    identity = json.loads((folder / "run/identity.json").read_bytes())
    name = cfg["project"]
    assert identity["project"] == name and identity["keep_models"] is True
    assert sha(encoded(targets)) == cfg["judge_sha256"]
    assert len({r["pr"] for r in targets}) == len(targets) == 6
    assert cfg["base"] == part["cut"]["base"] == identity["head"]
    for i, (target, merge) in enumerate(zip(targets, meta["merges"], strict=True), 1):
        assert target["id"] == merge["id"] == f"{name}-{i:02}"
        assert merge["repo"] == cfg["repository"] and merge["merged"] is True
        assert merge["pr"] == target["pr"] and merge["merge"] == target["commit"]
        assert target["test_count"] > 0 and 2 <= len(target["expected"]) <= 8
        assert len(set(target["expected"]) - set(target["absent"])) >= 2
    history = meta["history"]
    data, index = history["import_summary"], meta["publication"]
    assert data["commits"] == sum(history["commits"].values()) == cfg["history"] == 256
    assert data["head"] == cfg["base"]
    assert data["memory_revision"] == identity["revision"] == index["indexed_memory_revision"]
    paths = identity["catalog"]
    assert sorted(set(paths)) == paths
    assert all(
        p.startswith(cfg["source"] + "/")
        and p.endswith(".py")
        and ".." not in PurePosixPath(p).parts
        for p in paths
    )
    assert data["files"] == data["created"] == index["documents"] == len(paths)
    assert 0 < len(paths) == index["built_documents"] <= history["eligible_sources"]
    assert index["reused_documents"] == 0
    assert meta["sync_seconds"] > 0
    diag = judge.read_jsonl(folder / "controls.jsonl")
    for row in diag:
        assert set(row["arms"]) == {*judge.ARMS, "lexical"}
        assert set(row["pools"]) == {"dense", "bm25", "rrf"}
        assert 0 < len(row["pools"]["dense"]) <= 20
        assert len(row["pools"]["bm25"]) <= 20
        assert set(row["pools"]["rrf"]) <= set(row["pools"]["dense"] + row["pools"]["bm25"])
        for arm in row["arms"].values():
            assert len(set(arm["parents"])) == len(arm["parents"]) <= 5
            assert len(set(arm["visible"])) == len(arm["visible"])


def recompute(root=ROOT):
    selection = (root / "selection.json").read_bytes()
    assert sha(selection) == SELECTION
    parts = json.loads(selection)["projects"]
    assert tuple(p["freeze"]["project"] for p in parts) == PROJECTS
    evidence = root / "evidence"
    manifest = json.loads((evidence / "meta.json").read_bytes())
    assert manifest["selection_sha256"] == SELECTION
    all_cases, all_rows, projects = [], [], {}
    with TemporaryDirectory() as temp:
        for name, part in zip(PROJECTS, parts, strict=True):
            meta = manifest["projects"][name]
            folder = Path(temp) / name
            (folder / "run").mkdir(parents=True)
            for path in FILES:
                data = (evidence / name / path).read_bytes()
                assert sha(data) == meta["sha256"][path]
                (folder / path).write_bytes(data)
            for field in ("freeze", "judge"):
                (folder / (field + ".json")).write_bytes(encoded(part[field]))
            check_inputs(part, meta, folder)
            cases, rows = judge.project(folder)
            check_timing(rows, part["judge"])
            projects[name] = judge.aggregate(cases, rows)
            all_rows.extend(rows)
            all_cases.extend(cases)
    assert len(all_cases) == 18 and len(all_rows) == 78
    return dict(
        overall=judge.aggregate(all_cases, all_rows), projects=projects, cases=all_cases
    )


def main():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    report = recompute()
    assert report == json.loads((ROOT / "results.json").read_bytes())
    overall = report["overall"]
    print("Matched frozen results for", len(report["cases"]), "PRs and 78 deliveries")
    for mode in judge.MODES:
        s = overall[mode]
        print(
            mode,
            "top-3",
            s["correct3"],
            "/ 54",
            "visible",
            s["correct"],
            "/",
            s["targets"],
            "unstable",
            s["latency"]["unstable"],
        )
    print("Replay discrepancies", overall["unmatched"])


if __name__ == "__main__":
    main()
