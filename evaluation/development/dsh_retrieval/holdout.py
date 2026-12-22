"""Build a title-only holdout from public Git history. No API, patch or project execution."""

import argparse
import hashlib
import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

from cairn.dsh_history import package_test
from cairn.errors import CairnError
from cairn.git import check_oid, git
from cairn.safety import canonical, digest, relative, scan

# Ordered, project-level fallback only. The two historical dsh repositories
# and any previous questions cannot be passed through a command-line override.
PROJECTS = {
    "pytest": ("pytest-dev/pytest", "src/_pytest", "testing"),
    "matplotlib": ("matplotlib/matplotlib", "lib/matplotlib", "tests"),
    "sklearn": ("scikit-learn/scikit-learn", "sklearn", "tests"),
    "pandas": ("pandas-dev/pandas", "pandas", "tests"),
    "xarray": ("pydata/xarray", "xarray", "tests"),
    "sympy": ("sympy/sympy", "sympy", "tests"),
    "cpython": ("python/cpython", "Lib", "tests"),
}
HISTORY = 256
WINDOWS = (300, 600)
SAMPLE = 6
SEED = "cairn-dsh-entry-v1"
SKIP = re.compile(
    r"(?i)\b(?:revert|backport|cherry-pick|bump|dependabot|security|vulnerability|"
    r"CVE|exploit|auth(?:entication)?|credentials?|injection|passwords?|secrets?)\b"
    r"|https?://|(?:\w+/)+\w+\.py\b"
)


def title(subject, body):
    """Return the native PR title or a squash subject, never body instructions."""
    merged = re.match(r"^Merge pull request #(\d+)\b", subject)
    squash = re.search(r"\s+\(#(\d+)\)\s*$", subject)
    if merged:
        text = next((line.strip() for line in body.splitlines() if line.strip()), "")
        pr = int(merged[1])
    elif squash:
        text = subject[: squash.start()].strip()
        pr = int(squash[1])
    else:
        return None
    if (
        not 28 <= len(text) <= 240
        or len(re.findall(r"[A-Za-z][A-Za-z0-9_]*", text)) < 4
        or SKIP.search(text)
        or not text.isprintable()
    ):
        return None
    try:
        scan(text.encode())
    except CairnError:
        return None
    return pr, text


def split(paths, source, tests):
    code, checks = set(), set()
    for path in paths:
        if not path.endswith(".py"):
            continue
        if path.startswith(tests + "/"):
            checks.add(path)
        elif path.startswith(source + "/"):
            (checks if package_test(path, source) else code).add(path)
    return sorted(code), sorted(checks)


def changes(repo, parent, commit, source, tests):
    # File names only. Never open the implementation or tests added by the PR.
    data = git(
        repo,
        "diff",
        "--name-only",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        "-z",
        parent,
        commit,
        "--",
        source,
        tests,
    )
    paths = [relative(raw.decode()) for raw in data.split(b"\0") if raw.endswith(b".py")]
    return split(paths, source, tests)


def select(repo, project, tip, *, windows=WINDOWS, history=HISTORY, sample=SAMPLE):
    slug, source, tests = PROJECTS[project]
    # Work in a no-checkout mirror. Do not source hooks, import a package or run a build.
    rows = git(
        repo,
        "log",
        "--first-parent",
        "-z",
        "--format=%H%x00%s%x00%b",
        f"--max-count={max(windows) + history + 1}",
        check_oid(tip),
    ).split(b"\0")[:-1]
    commits = [
        (check_oid(oid.decode()), title(s.decode(errors="replace"), b.decode(errors="replace")))
        for oid, s, b in zip(rows[::3], rows[1::3], rows[2::3], strict=True)
    ]
    assert commits[0][0] == tip
    attempts = []
    for window in windows:
        if len(commits) <= window + history:
            continue
        base = commits[window][0]
        listing = git(repo, "ls-tree", "-rz", base).split(b"\0")[:-1]
        if any(entry.startswith(b"160000 ") for entry in listing):
            attempts.append(dict(window=window, reason="gitlinks"))
            continue
        known = {
            entry.partition(b"\t")[2].decode(errors="replace")
            for entry in listing
            if entry.startswith((b"100644 ", b"100755 "))
        }
        kept = []
        counts = Counter()
        seen = set()
        for pos, (commit, label) in enumerate(commits[:window]):
            if label is None:
                counts["no_usable_title"] += 1
                continue
            pr, task = label
            if pr in seen:
                counts["duplicate"] += 1
                continue
            seen.add(pr)
            parent = commits[pos + 1][0]
            try:
                code, checks = changes(repo, parent, commit, source, tests)
            except (UnicodeError, ValueError):
                counts["noncanonical_path"] += 1
                continue
            if not 2 <= len(code) <= 8 or not checks or len(known.intersection(code)) < 2:
                counts["scope"] += 1
                continue
            rank = hashlib.sha256(f"{SEED}/{slug}/{pr}".encode()).hexdigest()
            kept.append(
                (
                    rank,
                    dict(
                        pr=pr,
                        task=task,
                        task_hash=digest(task),
                        commit=commit,
                        parent=parent,
                        distance=window - pos,
                        expected=code,
                        absent=sorted(set(code) - known),
                        test_count=len(checks),
                        tests_digest=digest(checks),
                    ),
                )
            )
        attempts.append(dict(window=window, eligible=len(kept), excluded=dict(counts)))
        if len(kept) >= sample:
            selected = [record for _, record in sorted(kept)[:sample]]
            assert len({r["task_hash"] for r in selected}) == sample
            return dict(
                project=project,
                repository=slug,
                tip=tip,
                base=base,
                source=source,
                tests=tests,
                history=history,
                tracked_files=len(listing),
                attempts=attempts,
                cases=selected,
            )
    raise ValueError(f"Insufficient eligible history for {project}: {attempts}")


def freeze(manifest, folder):
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    queries, targets = [], []
    for index, record in enumerate(manifest["cases"], 1):
        name = f"{manifest['project']}-{index:02d}"
        task = record["task"]
        assert digest(task) == record["task_hash"]
        queries.append(dict(id=name, task=task, task_hash=record["task_hash"]))
        targets.append(dict(id=name, **{k: v for k, v in record.items() if k != "task"}))
    header = {k: v for k, v in manifest.items() if k != "cases"}
    for name, rows in (("queries", queries), ("judge", targets)):
        data = canonical(rows)
        header[name + "_sha256"] = hashlib.sha256(data).hexdigest()
        (folder / f"{name}.json").write_bytes(data)
    (folder / "freeze.json").write_bytes(canonical(header))
    return header


def cut(repo, frozen, root):
    """Transfer only the anchor and ancestors, with no shared or alternate object stores."""
    cfg = json.loads((frozen / "freeze.json").read_bytes())
    base = check_oid(cfg["base"])
    judge = (frozen / "judge.json").read_bytes()
    assert hashlib.sha256(judge).hexdigest() == cfg["judge_sha256"]
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    git(root, "init", "-q", "-b", "main", "--template=")
    subprocess.run(
        [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "protocol.allow=never",
            "-c",
            "protocol.file.allow=always",
            "fetch",
            "-q",
            "--no-write-fetch-head",
            "--no-tags",
            "--depth=" + str(cfg["history"] + 1),
            repo.resolve().as_uri(),
            base,
        ],
        cwd=root,
        env={
            "HOME": str(root.parent),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "PATH": "/usr/bin:/bin",
            "LANG": "C.UTF-8",
        },
        check=True,
        timeout=600,
    )
    git(root, "update-ref", "refs/heads/main", base)
    assert not git(root, "remote") and not (root / ".git/objects/info/alternates").exists()
    objects = set(
        git(
            root, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)", timeout=180
        ).splitlines()
    )
    reachable = set(
        git(
            root, "rev-list", "--objects", "--all", "--no-object-names", timeout=180
        ).splitlines()
    )
    assert objects == reachable
    assert all(row["commit"].encode() not in objects for row in json.loads(judge))
    depth = f"--max-count={cfg['history'] + 1}"
    assert git(root, "rev-list", "--first-parent", depth, base) == git(
        repo, "rev-list", "--first-parent", depth, base
    )
    git(root, "read-tree", "-mu", base, timeout=180)
    assert git(root, "rev-parse", "HEAD").decode().strip() == base
    return dict(
        base=base,
        objects=len(objects),
        reachable_sha256=hashlib.sha256(b"\n".join(sorted(objects))).hexdigest(),
        tree=git(root, "rev-parse", "HEAD^{tree}").decode().strip(),
    )


def main():
    if not __debug__:
        raise RuntimeError("Run with verification enabled")
    os.umask(0o077)
    cli = argparse.ArgumentParser()
    cli.add_argument("mirror", type=Path)
    cli.add_argument("project", choices=PROJECTS)
    cli.add_argument("out", type=Path)
    cli.add_argument("--tip")
    cli.add_argument("--cut", type=Path)
    args = cli.parse_args()
    repo = args.mirror.resolve()
    if args.cut:
        meta = json.loads((args.out / "freeze.json").read_bytes())
        assert meta["project"] == args.project
        proof = cut(repo, args.out, args.cut)
    else:
        tip = args.tip or git(repo, "rev-parse", "HEAD").decode().strip()
        proof = freeze(select(repo, args.project, tip), args.out)
    print(json.dumps(proof, sort_keys=True))


if __name__ == "__main__":
    main()
