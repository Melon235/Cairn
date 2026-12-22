"""Seal commitments before building. Export only when every blinded run has passed audit."""

import argparse
import os
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from audit import COUNT, STRATA, audit, read, sha, stamp, token, validate, write  # noqa: E402

PRODUCT = "0f9ee31fdbee95f59d382a34577615c15f0dd40f"
ATLAS = "4ab49bd38b2c30f9d25e9f8c9b3dea4eb396f3e4"
COUNTS = (
    "files",
    "symbol_only_files",
    "symbol_omissions",
    "binding_entries",
    "binding_files",
    "constant_entries",
    "constant_files",
    "large_files",
    "oversized_files",
    "parse_omissions",
    "created",
    "history_sha256",
    "facts_sha256",
    "skipped_changes",
    "commits",
)


def project_seal(folder):
    header = read(folder / "freeze.json")
    name = header["project"]
    target = read(folder / "judge.json")
    tasks = read(folder / "queries.json")
    merged = read(folder / "confirmed.json")
    cut = read(folder / "cut.json")
    assert cut["base"] == header["base"]
    assert name == folder.name and len(target) == len(tasks) == len(merged) == COUNT
    for part in ("queries", "judge"):
        assert header[part + "_sha256"] == sha((folder / (part + ".json")).read_bytes())
    assert tuple(row["stratum"] for row in target) == STRATA
    assert (
        len({r["pr"] for r in target}) == len({tuple(r["expected"]) for r in target}) == COUNT
    )
    rows = []
    for pos, (case, task, pr) in enumerate(zip(target, tasks, merged, strict=True), 1):
        assert set(pr) == {"repository", "number", "merged", "merge_commit_sha", "merged_at"}
        assert pr["merged"] is True and pr["repository"] == header["repository"]
        assert datetime.fromisoformat(pr["merged_at"]).tzinfo is not None
        assert pr["merge_commit_sha"] == case["commit"] and case["pr"] == pr["number"]
        assert task["id"] == case["id"] == f"{name}-{pos:02d}"
        assert case["task_hash"] == task["task_hash"] == stamp(task["task"])
        assert case["test_count"] and case["distance"] > 0
        assert case["expected"] == sorted(set(case["expected"]))
        assert set(case["absent"]) <= set(case["expected"])
        n = len(case["expected"])
        assert 3 <= n <= 8 and case["stratum"] == ("3-4" if n <= 4 else "5-8")
        item = dict(case, merged_at=pr["merged_at"])
        for field in ("expected", "absent"):
            item[field] = sorted(token(name, p) for p in case[field])
        rows.append(item)
    return dict(**header, cases=rows, cut=cut, confirmed_sha256=stamp(merged))


def create(args):
    assert re.fullmatch("[0-9a-f]{40}", args.protocol)
    projects = [project_seal(p) for p in args.folders]
    assert 0 < len(projects) <= 3 and len({p["repository"] for p in projects}) == len(projects)
    hashes = [q["task_hash"] for p in projects for q in p["cases"]]
    assert len(hashes) == len(set(hashes))
    write(
        args.output,
        dict(product=PRODUCT, atlas=ATLAS, protocol=args.protocol, projects=projects),
    )


def release(folder, entry, checked, slot):
    identity, timeline, limits = checked
    assert project_seal(folder) == entry and identity["slot"] == slot
    name = entry["project"]
    catalog = identity["catalog"]
    paths = set(catalog) | set().union(*(r["expected"] for r in read(folder / "judge.json")))
    mapped = {p: token(name, p) for p in paths}
    assert len(set(mapped.values())) == len(paths)
    identity["catalog"] = sorted(mapped[p] for p in catalog)
    for row in timeline:
        for file in row["files"]:
            file["path"] = mapped[file["path"]]
            del file["id"]
    validate(identity, timeline, limits, {r["id"]: r["task_hash"] for r in entry["cases"]})
    pub = read(folder / "publication.json")
    facts = read(folder / "facts.json")
    sync = read(folder / "synced.json")
    assert pub["head"] == facts["base"] == entry["base"]
    assert pub["files"] == pub["created"] == sync["documents"] == len(catalog)
    assert identity["revision"] == pub["memory_revision"] == sync["indexed_memory_revision"]
    assert (
        facts["snapshot"] == identity["snapshot"] and facts["fact_hash"] == pub["facts_sha256"]
    )
    assert pub["commits"] == entry["history"] and facts["history_hash"] == pub["history_sha256"]
    publication = {k: pub[k] for k in COUNTS}
    publication["receipt_count"] = len(pub["receipts"])
    assert (
        len(set(pub["receipts"])) == publication["receipt_count"] == (len(catalog) + 31) // 32
    )
    publication["receipts_sha256"] = stamp(pub["receipts"])
    index = {
        k: sync[k] for k in ("documents", "indexed_memory_revision", "generation", "pipeline")
    }
    readback = read(folder / "checked_index.json")
    assert index == readback
    hashes = {
        s: sha((folder / s).read_bytes())
        for s in (
            "run/identity.json",
            "run/complete",
            "run/timing.jsonl",
            "run/limits.json",
            "publication.json",
            "synced.json",
            "checked_index.json",
            "facts.json",
        )
    }
    return dict(
        identity=identity,
        publication=publication,
        index=index,
        facts=facts,
        timing=timeline,
        limits=limits,
        private_sha256=hashes,
        selection=stamp(entry),
    )


def export(args):
    selection = read(args.selection)
    assert selection["product"] == PRODUCT and selection["atlas"] == ATLAS
    projects = selection["projects"]
    assert [p["project"] for p in projects] == [p.name for p in args.folders]
    checked = [audit(p) for p in args.folders]
    data = [
        release(p, entry, checks, i)
        for i, (p, entry, checks) in enumerate(
            zip(args.folders, projects, checked, strict=True)
        )
    ]
    args.output.mkdir(parents=True, exist_ok=False)
    for bundle in data:
        write(args.output / (bundle["identity"]["project"] + ".json"), bundle)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable verification")
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("folders", type=Path, nargs="+")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--protocol")
    mode.add_argument("--selection", type=Path)
    opts = parser.parse_args()
    (create if opts.protocol else export)(opts)
