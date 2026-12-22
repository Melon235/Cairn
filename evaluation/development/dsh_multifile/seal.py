"""Freeze commitments before import. Only run export after all blinded audits finish."""

import argparse
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from trace_audit import BLOCK, LISTS, audit, read, sha, stamp, token, write  # noqa: E402

PRODUCT = "6a9840b1dabaca881a1c90180d2931266df70dd5"
ATLAS = "4ab49bd38b2c30f9d25e9f8c9b3dea4eb396f3e4"


def project_seal(folder):
    header = read(folder, "freeze.json")
    name = header["project"]
    target = read(folder, "judge.json")
    tasks = read(folder, "queries.json")
    merged = read(folder, "confirmed.json")
    assert name == folder.name and len(target) == len(tasks) == len(merged) == 10
    for part in ("queries", "judge"):
        assert header[part + "_sha256"] == sha((folder / (part + ".json")).read_bytes())
    assert [r["stratum"] for r in target] == list(BLOCK) * 2
    assert len({r["pr"] for r in target}) == len({r["task_hash"] for r in target}) == 10
    rows = []
    for pos, (case, task, pr) in enumerate(zip(target, tasks, merged, strict=True), 1):
        assert set(pr) == {"repository", "number", "merged", "merge_commit_sha", "merged_at"}
        assert (
            pr["merged"] is True
            and pr["merged_at"]
            and pr["repository"] == header["repository"]
        )
        assert pr["merge_commit_sha"] == case["commit"] and case["pr"] == pr["number"]
        assert task["id"] == case["id"] == f"{name}-{pos:02d}"
        assert case["task_hash"] == task["task_hash"] == stamp(task["task"])
        assert case["test_count"] and case["distance"] > 0
        item = dict(case, merged_at=pr["merged_at"])
        for field in ("expected", "absent"):
            item[field] = sorted(token(name, path) for path in case[field])
        rows.append(item)
    return dict(
        **header, cases=rows, cut=read(folder, "cut.json"), confirmed_sha256=stamp(merged)
    )


def create(args):
    projects = [project_seal(p) for p in args.folders]
    assert 0 < len(projects) <= 3 and len(projects) == len({p["repository"] for p in projects})
    ids = [r["task_hash"] for p in projects for r in p["cases"]]
    assert len(ids) == len(set(ids))
    write(
        args.output,
        dict(product=PRODUCT, atlas=ATLAS, protocol=args.protocol, projects=projects),
    )


def release(folder, entry, checked):
    identity, timeline, controls = checked
    name = entry["project"]
    assert project_seal(folder) == entry
    paths = set(identity.pop("catalog")) | set().union(
        *(r["expected"] for r in read(folder, "judge.json"))
    )
    mapped = {p: token(name, p) for p in paths}
    assert len(set(mapped.values())) == len(paths)
    catalog = sorted(mapped[p] for p in read(folder / "run", "identity.json")["catalog"])
    for row in timeline:
        for k in ("visible", "locators", "call_sites"):
            row[k] = [mapped[p] for p in row[k]]
    for c in controls:
        for k, ls in c["pools"].items():
            c["pools"][k] = [mapped[p] for p in ls]
        for arm in c["arms"].values():
            for k in LISTS:
                arm[k] = [mapped[p] for p in arm[k]]
    receipt = read(folder, "publication.json")
    assert receipt["head"] == entry["base"] and receipt["files"] == receipt["created"] == len(
        catalog
    )
    assert identity["revision"] == receipt["memory_revision"]
    assert receipt["commits"] == entry["history"]
    keys = (
        "files",
        "symbol_only_files",
        "symbol_omissions",
        "binding_entries",
        "binding_files",
        "created",
        "history_sha256",
        "facts_sha256",
        "skipped_changes",
        "commits",
    )
    publication = {k: receipt[k] for k in keys}
    publication["receipt_count"] = len(receipt["receipts"])
    assert (
        len(set(receipt["receipts"]))
        == publication["receipt_count"]
        == (len(catalog) + 31) // 32
    )
    hashes = {
        s: sha((folder / s).read_bytes())
        for s in (
            "controls.jsonl",
            "run/identity.json",
            "run/complete",
            "run/timing.jsonl",
            "publication.json",
        )
    }
    return dict(
        identity=identity,
        publication=publication,
        catalog=catalog,
        timing=timeline,
        controls=controls,
        private_sha256=hashes,
        selection=stamp(entry),
    )


def export(args):
    selection = read(args.selection.parent, args.selection.name)
    projects = selection["projects"]
    assert [p["project"] for p in projects] == [p.name for p in args.folders]
    checked = [audit(p) for p in args.folders]
    data = [
        release(folder, entry, analysis)
        for folder, entry, analysis in zip(args.folders, projects, checked, strict=True)
    ]
    args.output.mkdir(parents=True, exist_ok=False)
    for row in data:
        write(args.output / (row["identity"]["project"] + ".json"), row)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("folders", type=Path, nargs="+")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--protocol")
    mode.add_argument("--selection", type=Path)
    opts = parser.parse_args()
    (create if opts.protocol else export)(opts)
