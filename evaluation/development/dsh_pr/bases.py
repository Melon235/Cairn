"""Cut an ancestor-only repository for each instance. No shared objects or PR refs."""

import hashlib
import json
import os
import subprocess as sp
import sys
from pathlib import Path

w = Path(os.environ["W"])
r = Path(os.environ["R"])


def git(repo, *args):
    return sp.check_output(
        ["git", "-C", repo, "-c", "core.hooksPath=/dev/null", *args],
        env={
            "HOME": str(w / "empty"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_TERMINAL_PROMPT": "0",
            "PATH": "/usr/bin:/bin",
            "LC_ALL": "C.UTF-8",
        },
    )


def sha(b):
    return hashlib.sha256(b).hexdigest()


for entry in json.loads((Path(__file__).with_name("selection.json")).read_bytes())[
    : int(sys.argv[1])
]:
    q = str(entry["pr"])
    tip = entry["merged"]
    root = w / "cases" / q
    start = git(r, "rev-parse", tip + "~" + str(entry["commits"])).decode().strip()
    a = root / "base"
    if not a.exists():
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        a.mkdir(mode=0o700)
        git(a, "init", "-q", "-b", "main", "--template=")
        git(
            a,
            "fetch",
            "-q",
            "--no-write-fetch-head",
            "--no-tags",
            "--depth=2048",
            r.as_uri(),
            start,
        )
        git(a, "update-ref", "refs/heads/main", start)
        git(a, "read-tree", "-mu", start)
        git(a, "reflog", "expire", "--expire=all", "--all")
    assert git(a, "rev-parse", "HEAD").decode().strip() == start
    assert git(a, "rev-list", "--all") == git(r, "rev-list", "--max-count=2048", start)
    assert not git(a, "remote") and not (a / ".git/objects/info/alternates").exists()
    reachable = git(a, "rev-list", "--objects", "--all", "--no-object-names").splitlines()
    objects = git(
        a, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)"
    ).splitlines()
    assert set(objects) == set(reachable)
    for new in git(r, "rev-list", start + ".." + tip).splitlines():
        assert new not in objects
    files = git(a, "ls-files", "-z").split(b"\0")[:-1]
    for name in [b"AGENTS.md", b".env", b"CLAUDE.md"]:
        assert name not in files
    entry.update(
        start=start,
        tree=git(a, "rev-parse", "HEAD^{tree}").decode().strip(),
        count=len(files),
        commits_available=len(git(a, "rev-list", "--all").splitlines()),
        objects=len(objects),
        reachable_sha256=sha(b"\n".join(sorted(objects))),
    )
    (root / "origin.json").write_text(json.dumps(entry, indent=2) + "\n")
    print(q, start, len(objects), len(files), flush=True)
