"""Retrieve actual file locations using only a released source snapshot and public symptoms."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

from materials import selected

import cairn
from cairn.git import git
from tests.integration.p17_product import cli

INPUT = Path("/input")
QUERIES = {
    "paths": "set_key quote_mode escaped backslash parse_value read_regex repeated path",
    "empty": "get stored_value dotenv_values parse_binding empty comment",
}


def commit(repo, description):
    git(repo, "add", "--all")
    git(
        repo,
        "-c",
        "user.email=dev@example.invalid",
        "-c",
        "user.name=Dev",
        "commit",
        "-qm",
        description,
    )


def create(repo, files):
    repo.mkdir()
    git(repo, "init", "-q", "-b", "fixture")
    for path, body in files.items():
        p = repo / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body)
    commit(repo, "Pinned public sources")
    assert git(repo, "rev-list", "--count", "--all").strip() == b"1"
    assert not git(repo, "remote").strip()
    assert set(git(repo, "ls-files", "-z").decode().strip("\0").split("\0")) == set(files)
    actual = git(repo, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)").split()
    expected = git(repo, "rev-list", "--objects", "--no-object-names", "HEAD").split()
    assert set(actual) == set(expected) and not (repo / ".git/objects/info/alternates").exists()


def bind(root, repo, cfg, project):
    cli(
        repo,
        cfg,
        "project",
        "bind",
        "--project",
        project,
        "--workspace",
        "p17",
        "--home",
        root / "data",
    )
    cli(repo, cfg, "migrate")


def index(repo, cfg, source_root="src"):
    out = subprocess.run(
        [
            sys.executable,
            "-IB",
            "-m",
            "cairn.history_index",
            "--config",
            cfg,
            "--source-root",
            source_root,
            "--commits",
            "1800",
        ],
        cwd=repo,
        capture_output=True,
        check=True,
        timeout=90,
    )
    return json.loads(out.stdout)


def recall(repo, cfg, task):
    result = cli(repo, cfg, "dsh-recall", payload=dict(task=task, details=True, max_bytes=8192))
    assert result["ranking"] == "LOCAL_BM25"
    paths = []
    for entry in result["evidence"]:
        if entry["kind"] == "IMPLEMENTATION_FACT":
            path = entry["title"]
            assert path in entry["sources"] and (repo / path).is_file()
            body = (repo / path).read_bytes()
            assert (
                cli(repo, cfg, "source", path)["content_sha256"]
                == hashlib.sha256(body).hexdigest()
            )
            paths.append(path)
    return paths


def test_discovery(tmp_path):
    assert Path(cairn.__file__).is_relative_to(sys.prefix)
    repo, cfg = tmp_path / "work", tmp_path / "cfg"
    create(repo, selected(INPUT / "dotenv", "dotenv"))
    bind(tmp_path, repo, cfg, "dotenv")
    report = index(repo, cfg)
    assert report["files"] == report["created"] == 8
    for key, task in QUERIES.items():
        paths = recall(repo, cfg, task)
        print("SOURCES", key, *paths, flush=True)
        assert paths
