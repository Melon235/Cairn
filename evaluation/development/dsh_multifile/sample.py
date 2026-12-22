"""Pre-registered, title-only PR sampling. Access only Git headers, paths and tree metadata."""

import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

from cairn.dsh_history import _files, package_test
from cairn.errors import CairnError
from cairn.git import check_oid, git
from cairn.safety import canonical, digest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dsh_retrieval"))
from holdout import changes, cut, freeze, title  # noqa: E402

# Stop at the third complete, confirmed project. Exclude all prior experimental repos.
PROJECTS = {
    "pandas": ("pandas-dev/pandas", "pandas", "tests"),
    "sphinx": ("sphinx-doc/sphinx", "sphinx", "tests"),
    "dask": ("dask/dask", "dask", "tests"),
    "xarray": ("pydata/xarray", "xarray", "tests"),
    "astropy": ("astropy/astropy", "astropy", "tests"),
    "pydantic": ("pydantic/pydantic", "pydantic", "tests"),
    "sympy": ("sympy/sympy", "sympy", "tests"),
    "sqlfluff": ("sqlfluff/sqlfluff", "src/sqlfluff", "test"),
    "networkx": ("networkx/networkx", "networkx", "tests"),
    "bokeh": ("bokeh/bokeh", "src/bokeh", "tests"),
    "pylint": ("pylint-dev/pylint", "pylint", "tests"),
    "vision": ("pytorch/vision", "torchvision", "test"),
    "ipython": ("ipython/ipython", "IPython", "tests"),
    "cpython": ("python/cpython", "Lib", "tests"),
}
HISTORY = 256
WINDOWS = (300, 600, 1200, 1800)
DEPTH = 2304
SEED = "cairn-multifile-pr-v1"
SCHEDULE = ("5-8", "3-4", "2", "3-4", "5-8") * 2
EXCLUDE = re.compile(
    r"(?i)\.py\b|\b(?:renovate|bot|typos?|pre-commit|lint(?:er|ing)?|black|"
    r"format(?:ter|ting)?|ruff|isort|ghsa|dos|csrf|xss|rce|malware|overflow attack)\b"
)


def choose(candidates):
    pools = {key: [] for key in set(SCHEDULE)}
    used_titles, used_targets = set(), set()
    for row in sorted(candidates, key=lambda x: (x["rank"], x["pr"])):
        key = tuple(row["expected"])
        if key in used_targets or row["task_hash"] in used_titles:
            continue
        used_targets.add(key)
        used_titles.add(row["task_hash"])
        pools[row["stratum"]].append(row)
    counts = {k: len(pools[k]) for k in sorted(pools)}
    if any(counts[k] < n for k, n in Counter(SCHEDULE).items()):
        return [], counts
    return [pools[k].pop(0) for k in SCHEDULE], counts


def consider(repo, project, tip, *, reject=()):
    slug, source, tests = PROJECTS[project]
    rows = git(
        repo,
        "log",
        "--first-parent",
        "-z",
        "--format=%H%x00%s%x00%b",
        f"--max-count={max(WINDOWS) + HISTORY + 1}",
        check_oid(tip),
    ).split(b"\0")[:-1]
    commits = [
        (check_oid(oid.decode()), title(s.decode(errors="replace"), b.decode(errors="replace")))
        for oid, s, b in zip(rows[::3], rows[1::3], rows[2::3], strict=True)
    ]
    assert commits[0][0] == tip
    attempts = []
    cached = {}
    for window in WINDOWS:
        if len(commits) <= window + HISTORY:
            break
        base = commits[window][0]
        listing = git(repo, "ls-tree", "-rz", base).split(b"\0")[:-1]
        if any(row.startswith(b"160000 ") for row in listing):
            attempts.append(dict(window=window, reason="submodule"))
            continue
        known = {
            entry.partition(b"\t")[2].decode(errors="replace")
            for entry in listing
            if entry.startswith((b"100644 ", b"100755 "))
        }
        implementation = {p for p in _files(repo, base, source) if not package_test(p, source)}
        if len(known) < 500 or not 80 <= len(implementation) <= 4096:
            attempts.append(
                dict(
                    window=window,
                    reason="size",
                    tracked=len(known),
                    source_files=len(implementation),
                )
            )
            continue
        kept = []
        counts = Counter()
        seen = set()
        for position, (commit, label) in enumerate(commits[:window]):
            if label is None or EXCLUDE.search(label[1]):
                counts["title"] += 1
                continue
            pr, task = label
            if pr in seen or pr in reject:
                counts["duplicate_or_rejected"] += 1
                continue
            seen.add(pr)
            parent = commits[position + 1][0]
            if commit not in cached:
                try:
                    cached[commit] = changes(repo, parent, commit, source, tests)
                except (UnicodeError, ValueError, CairnError):
                    cached[commit] = None
            if cached[commit] is None:
                counts["unreadable_paths"] += 1
                continue
            code, checks = cached[commit]
            n = len(code)
            if not checks or not 2 <= n <= 8 or 3 * len(known.intersection(code)) < 2 * n:
                counts["scope"] += 1
                continue
            kept.append(
                dict(
                    pr=pr,
                    task=task,
                    task_hash=digest(task),
                    commit=commit,
                    parent=parent,
                    distance=window - position,
                    expected=code,
                    absent=sorted(set(code) - known),
                    test_count=len(checks),
                    tests_digest=digest(checks),
                    stratum="2" if n == 2 else "3-4" if n <= 4 else "5-8",
                    rank=hashlib.sha256(f"{SEED}/{slug}/{pr}".encode()).hexdigest(),
                )
            )
        chosen, eligible = choose(kept)
        attempts.append(
            dict(window=window, eligible=eligible, excluded=dict(counts), total=len(kept))
        )
        if chosen:
            return dict(
                project=project,
                repository=slug,
                tip=tip,
                base=base,
                source=source,
                tests=tests,
                history=HISTORY,
                tracked_files=len(known),
                source_files=len(implementation),
                attempts=attempts,
                rejected=sorted(reject),
                cases=chosen,
            )
    return dict(project=project, repository=slug, tip=tip, attempts=attempts, cases=[])


def main():
    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("project", choices=PROJECTS)
    parser.add_argument("repo", type=Path)
    parser.add_argument("tip")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--reject", type=int, action="append", default=[])
    parser.add_argument("--confirm", type=Path)
    args = parser.parse_args()
    proposal = consider(args.repo, args.project, args.tip, reject=args.reject)
    audit = {k: v for k, v in proposal.items() if k != "cases"}
    audit["requests"] = [dict(number=r["pr"], sha=r["commit"]) for r in proposal["cases"]]
    if not args.confirm:
        print(json.dumps(audit, sort_keys=True))
        return
    assert proposal["cases"]
    proof = json.loads(args.confirm.read_bytes())
    assert len(proof) == len(SCHEDULE)
    for q, p in zip(audit["requests"], proof, strict=True):
        assert p["repository"] == proposal["repository"] and p["merged"] is True
        assert q["number"] == p["number"] and q["sha"] == p["merge_commit_sha"]
    header = freeze(proposal, args.folder)
    report = cut(args.repo, args.folder, args.folder / "base")
    (args.folder / "cut.json").write_bytes(canonical(report))
    (args.folder / "confirmed.json").write_bytes(canonical(proof))
    print(args.project, header["queries_sha256"], header["judge_sha256"], report["tree"])


if __name__ == "__main__":
    main()
