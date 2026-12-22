"""Measure reference size and exact source overlap before opening the new assignments."""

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
    pins = sorted(older | starts | {"4ab49bd38b2c30f9d25e9f8c9b3dea4eb396f3e4"})
    assert int(git(repo, "rev-list", "--count", *pins)) == 315
    prior_objects = {
        line.split()[0]
        for line in git(repo, "rev-list", "--objects", *pins).decode().splitlines()
    }
    report = {}
    for row in cases:
        paths = set(row["reference_files"])
        assert paths
        target = {
            p: git(repo, "rev-parse", row["reference"] + ":" + p).decode().strip()
            for p in paths
        }

        def match(revisions, target=target):
            return sorted(k for k in revisions if target.items() <= trees[k].items())

        reused = sorted(p for p, oid in target.items() if oid in prior_objects)
        assert not reused
        report[row["id"]] = dict(
            referenced_blobs_found_in_prior_history=reused,
            start_files_seen={
                p: sum(trees[k].get(p) == trees[row["start"]].get(p) for k in older)
                for p in paths
                if p in trees[row["start"]]
            },
            blind_test_lines=len(
                (HERE / "blind" / (row["id"] + ".py")).read_text().splitlines()
            ),
            probe_lines=len((HERE / "probes" / (row["id"] + ".py")).read_text().splitlines()),
            faults=len(row["faults"]),
            start_source_also_at=sorted(k for k in older if trees[k] == trees[row["start"]]),
            files_checked=len(paths),
            history_also_old=row["history"] in older,
            old_snapshots_containing_reference=match(older),
            other_starts_containing_reference=match(starts - {row["start"]}),
        )
    return report


def sample(repo):
    current = json.loads((HERE / "cases.json").read_bytes())
    validate(repo, current)
    previous = json.loads((HERE.with_name("g11") / "cases.json").read_bytes())
    return dict(
        excluded=len(exposed()),
        points=len({rev for q in current for rev in [q["start"], *q["commits"]]}),
        g11=describe(repo, previous),
        g12=describe(repo, current),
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
    for key in ("g11", "g12"):
        print(key, {k: v for k, v in data[key].items() if k != "by_case"})
    print(
        "Full named sources in at least one prior snapshot",
        [k for k, v in data["overlap"].items() if v["old_snapshots_containing_reference"]],
    )
