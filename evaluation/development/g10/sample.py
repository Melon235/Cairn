"""Describe (not select by outcome) historical patch size and exposure boundaries."""

import argparse
import json
import sys
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parent))
from screen import HERE, exposed, git, validate


def describe(repo, cases):
    answer = {}
    for q in cases:
        files = q["reference_files"]
        stats = git(
            repo, "diff", "--no-renames", "--numstat", q["start"], q["reference"], "--", *files
        )
        changes = [r.split("\t") for r in stats.decode().splitlines()]
        assert {r[2] for r in changes} == set(files)
        answer[q["id"]] = dict(
            files=len(changes), lines=sum(int(a) + int(d) for a, d, _ in changes)
        )
    return dict(
        by_case=answer,
        median_files=median(x["files"] for x in answer.values()),
        median_lines=median(x["lines"] for x in answer.values()),
        multi_file=sum(x["files"] > 1 for x in answer.values()),
    )


def overlap(repo, cases):
    # An unassigned change can still occur in an unrelated project's later history.
    # Same path and byte-identical blob only. This does not measure actual exposure.
    older = exposed()
    starts = {q["start"] for q in cases}
    trees = {}
    for rev in older | starts:
        tree = git(repo, "ls-tree", "-r", rev, "--", "src/atlasrag", "benchmarks")
        trees[rev] = {
            key: head.split()[-1]
            for line in tree.decode().splitlines()
            for head, key in [line.split("\t", 1)]
        }
    report = {}
    for row in cases:
        paths = {p for p in row["reference_files"] if Path(p).name != "__init__.py"}
        assert paths
        target = {
            p: git(repo, "rev-parse", row["reference"] + ":" + p).decode().strip()
            for p in paths
        }

        def match(revisions, target=target):
            return sorted(k for k in revisions if target.items() <= trees[k].items())

        report[row["id"]] = dict(
            files_checked=len(paths),
            history_also_old=row["history"] in older,
            old_snapshots_containing_reference=match(older),
            other_starts_containing_reference=match(starts - {row["start"]}),
        )
    return report


def sample(repo):
    current = json.loads((HERE / "cases.json").read_bytes())
    validate(repo, current)
    previous = json.loads((HERE.with_name("g9_research") / "candidates.json").read_bytes())
    return dict(
        excluded=len(exposed()),
        points=sum(1 + len(q["commits"]) for q in current),
        g9=describe(repo, previous),
        g10=describe(repo, current),
        overlap=overlap(repo, current),
    )


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--repo", required=True, type=Path)
    args.add_argument("--save", action="store_true")
    opts = args.parse_args()
    data = sample(opts.repo.resolve())
    path = HERE / "sample.json"
    if opts.save:
        with path.open("x") as out:
            json.dump(data, out, sort_keys=True, indent=2)
            out.write("\n")
    assert data == json.loads(path.read_bytes())
    for key in ("g9", "g10"):
        print(key, {k: v for k, v in data[key].items() if k != "by_case"})
    print(
        "Full named sources in at least one prior snapshot",
        [k for k, v in data["overlap"].items() if v["old_snapshots_containing_reference"]],
    )
