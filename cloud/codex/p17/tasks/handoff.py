"""Replay three handoffs using clean public trees and the installed distribution."""

import os
import subprocess
import sys

import pytest
from delta import PATCHES, apply
from discovery import INPUT, QUERIES, bind, commit, create, index, recall
from materials import HERE, selected

from cairn.git import git
from tests.integration.p17_product import ROOT, START, cli


def fresh(cfg, repo, key):
    env = dict(
        PATH="/usr/local/bin:/usr/bin:/bin",
        HOME="/tmp",
        LANG="C.UTF-8",
        CAIRN_DSN=os.environ["CAIRN_DSN"],
    )
    proc = subprocess.run(
        [sys.executable, "-IB", HERE / "receiver.py", cfg, key],
        cwd=repo,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        env=env,
        check=False,
        timeout=150,
    )
    # A failing receiver never prints the captured history, credentials or server logs.
    if proc.returncode:
        import re

        lines = re.findall(rb'File "[^"]*receiver.py", line (\d+)', proc.stderr)
        raise AssertionError(("Receiver stopped", lines))
    return proc.stdout.decode().strip()


def local_tree(repo):
    # Fetch exactly the measured first-parent history. A synthetic root discards attribution.
    repo.mkdir()
    git(repo, "init", "-q", "-b", "fixture")
    pack = git(
        ROOT,
        "pack-objects",
        "--revs",
        "--stdout",
        "--no-reuse-delta",
        data=(START + "\n").encode(),
    )
    git(repo, "index-pack", "--stdin", "--strict", data=pack)
    git(repo, "checkout", "-q", "--detach", START)
    actual = git(repo, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)").split()
    expected = git(repo, "rev-list", "--objects", "--no-object-names", "HEAD").split()
    assert set(actual) == set(expected)
    assert not git(repo, "remote") and not (repo / ".git/objects/info/alternates").exists()


def handoff(repo, cfg, project, key, body, paths):
    state = cli(repo, cfg, "status")
    sources = []
    for n, p in enumerate(paths):
        live = cli(repo, cfg, "source", p)
        sources.append(
            dict(
                source_id="input" + str(n),
                kind="code",
                repo=project,
                path=p,
                code_commit=live["code_commit"],
                content_sha256=live["content_sha256"],
            )
        )
    payload = dict(
        project_id=project,
        workspace_id="p17",
        change_id="handoff-" + key,
        idempotency_key="step-" + key,
        expected_memory_revision=state["committed_memory_revision"],
        code_snapshot=state["code_snapshot"],
        summary="Installed work-order handoff",
        operations=[
            dict(
                op="create",
                record=dict(
                    kind="LESSON",
                    title="Handoff " + key,
                    body=body,
                    conditions=["After restarting this work order"],
                    sources=sources,
                ),
            )
        ],
    )
    cli(repo, cfg, "capture", "-", payload=payload, discard=True)


@pytest.mark.parametrize("key", ["history", "paths", "empty"])
def test_sourced_recovery_in_new_client(tmp_path, key):
    repo, cfg = tmp_path / "work", tmp_path / "cfg"
    if key == "history":
        local_tree(repo)
        project = "cairn"
        task = "dsh_history collect publish first-parent history Python facts source"
        paths = ["src/cairn/dsh_history.py"]
    else:
        files = selected(INPUT / "dotenv", "dotenv")
        project = "dotenv" + key
        task = QUERIES[key]
        start, last = (
            ("paths-write", "paths-read") if key == "paths" else ("empty-get", "empty-comment")
        )
        paths = [PATCHES[start], PATCHES[last]]
        create(repo, files)
    bind(tmp_path, repo, cfg, project)
    original = index(repo, cfg)
    assert original["files"] == original["created"] == (61 if key == "history" else 8)
    sources = recall(repo, cfg, task)
    assert set(paths) <= set(sources), (key, sources)
    ranks = [sources.index(p) + 1 for p in paths]
    if key == "history":
        body = f"Verify {original['files']} imported facts at {original['facts_sha256']} without writing again."
    else:
        apply(repo, start)
        (repo / "review.patch").write_bytes((HERE / "patches" / (last + ".patch")).read_bytes())
        commit(repo, "Stage the reviewed parser change and the first part of the fix")
        body = (
            "Finish the reviewed parser update in "
            + paths[-1]
            + ". "
            + (
                "Keep the adjacent assignment after a quoted path."
                if key == "paths"
                else "Treat a spaced comment as an empty value and preserve literal hashes."
            )
        )
    assert fresh(cfg, repo, key) == "STOP"
    assert git(repo, "status", "--porcelain") == b""
    handoff(repo, cfg, project, key, body, paths)
    assert fresh(cfg, repo, key) == ("VERIFIED" if key == "history" else "UPDATED")
    receipt = cli(repo, cfg, "change-get", "step-" + key)
    if key == "history":
        assert git(repo, "status", "--porcelain") == b""
        with (repo / paths[0]).open("ab") as stream:
            stream.write(b"\n")
    else:
        assert git(repo, "diff", "--name-only").decode().splitlines() == [paths[1]]
        expected = tmp_path / "expected"
        create(expected, files)
        apply(expected, start)
        apply(expected, last)
        assert all((repo / p).read_bytes() == (expected / p).read_bytes() for p in paths)
    commit(repo, "Finish the step and advance the code snapshot")
    assert fresh(cfg, repo, key) == "STOP"
    assert cli(repo, cfg, "change-get", "step-" + key) == receipt
    assert git(repo, "status", "--porcelain") == b""
    print("HANDOFF", key, "sources", ranks, "retained receipt, stale step blocked", flush=True)


@pytest.mark.parametrize("fault", ["different_fix", "unmatched_target", "absent_source"])
def test_fresh_but_wrong_work_order_cannot_authorize_a_change(tmp_path, fault):
    # The source, receipt and lesson are all current. Each case violates a separate constraint.
    project = "guard" + fault.replace("_", "")
    repo, cfg = tmp_path / "work", tmp_path / "cfg"
    create(repo, selected(INPUT / "dotenv", "dotenv"))
    bind(tmp_path, repo, cfg, project)
    apply(repo, "paths-write")
    name = "empty-comment" if fault == "different_fix" else "paths-read"
    (repo / "review.patch").write_bytes((HERE / "patches" / (name + ".patch")).read_bytes())
    commit(repo, "Use a different constraint for the handoff")
    paths = [PATCHES["paths-write"], PATCHES["paths-read"]]
    body = (
        "Finish the reviewed parser update in "
        + paths[int(fault != "unmatched_target")]
        + ". Preserve other keys."
    )
    if fault == "absent_source":
        paths.pop()
    handoff(repo, cfg, project, "paths", body, paths)
    state = cli(repo, cfg, "status")
    receipt = cli(repo, cfg, "change-get", "step-paths")
    assert receipt["durability"] == "COMMITTED"
    assert fresh(cfg, repo, "paths") == "STOP"
    assert (
        cli(repo, cfg, "status")["committed_memory_revision"]
        == state["committed_memory_revision"]
    )
    assert git(repo, "status", "--porcelain") == b""
    print("HANDOFF", fault, "blocked", flush=True)
