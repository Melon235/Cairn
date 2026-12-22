"""No external project, host service or model is required for the selection checks."""

import json
import os
import subprocess

import pytest
from holdout import cut, freeze, select, split, title

from cairn.dsh_history import collect
from cairn.git import git
from cairn.safety import digest


def fixture(mirror):
    mirror.mkdir()

    def vcs(*args):
        return subprocess.check_output(
            [
                "git",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                *args,
            ],
            cwd=mirror,
            env={
                "PATH": os.environ["PATH"],
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
            },
            text=True,
        ).strip()

    vcs("init", "--template=", "-q", "-b", "main")
    (mirror / "src/_pytest").mkdir(parents=True)
    (mirror / "testing").mkdir()
    for i in range(8):
        for file in ("src/_pytest/run.py", "src/_pytest/watch.py", "testing/test_watch.py"):
            (mirror / file).write_text(f"def operation{i}(): pass\n")
        if i >= 4:
            (mirror / f"src/_pytest/new{i}.py").write_text("def futureAnswer(): pass\n")
        vcs("add", ".")
        if i == 7:
            vcs(
                "commit",
                "-qm",
                "Merge pull request #107 from test/branch",
                "-m",
                "Handle blank configuration for batch actions\n\nignored discussion",
            )
        else:
            vcs(
                "commit",
                "-qm",
                f"Handle condition number {i} when opening channels (#{100 + i})",
            )
    return vcs("rev-parse", "HEAD")


def test_queries_are_distinct_from_judge_and_future_objects_are_absent(tmp_path):
    mirror = tmp_path / "mirror"
    tip = fixture(mirror)
    args = dict(windows=(3, 4), history=2, sample=4)
    manifest = select(mirror, "pytest", tip, **args)
    assert len(manifest["attempts"]) == 2
    assert select(mirror, "pytest", tip, **args) == manifest
    assert all(len(c["absent"]) == 1 and len(c["expected"]) == 3 for c in manifest["cases"])
    frozen = tmp_path / "frozen"
    freeze(manifest, frozen)
    with pytest.raises(FileExistsError):
        freeze(manifest, frozen)
    raw = (frozen / "queries.json").read_bytes()
    assert all(t not in raw for t in (b"src/", b"commit", b"expected", b"discussion", b'pr"'))
    assert all(digest(entry["task"]) == entry["task_hash"] for entry in json.loads(raw))
    anchor = tmp_path / "anchor"
    info = cut(mirror, frozen, anchor)
    assert git(anchor, "rev-parse", "HEAD").decode().strip() == info["base"]
    assert not (anchor / "src/_pytest/new4.py").exists()
    history = collect(
        anchor, "public", info["base"], "src/_pytest", "testing", 2, package_tests=True
    )
    assert len(history.drafts) == 2 and len(history.commits) == 2
    assert not any("futureAnswer" in f.body for f in history.drafts)
    (frozen / "judge.json").write_bytes(b"[]")
    with pytest.raises(AssertionError):
        cut(mirror, frozen, tmp_path / "tampered")


def test_title_filter_and_scope_are_frozen():
    assert title("Tiny issue (#2)", "") is None
    assert title("Handle default rendering when arguments are omitted", "") is None
    assert title("Handle default rendering in a/b.py (#3)", "") is None
    assert title(
        "Merge pull request #4 from owner/branch",
        "\nDefault behavior for unknown arguments\nsecond",
    ) == (
        4,
        "Default behavior for unknown arguments",
    )
    paths = [
        "pkg/code.py",
        "pkg/sub/tests/test_x.py",
        "pkg/test_core.py",
        "tools/o.py",
        "pkg/tests/one.txt",
        "tests/extra.py",
        "pkg/sub/code.py",
    ]
    assert split(paths, "pkg", "tests") == (
        ["pkg/code.py", "pkg/sub/code.py"],
        ["pkg/sub/tests/test_x.py", "pkg/test_core.py", "tests/extra.py"],
    )
