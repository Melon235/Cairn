"""Check the local audit supervisor without starting a repository test or service."""

import subprocess
import sys

import pytest

from cloud.codex.p22 import archive, reap


@pytest.mark.parametrize("status", (0, 7))
def test_wait_for_adopted_descendant_and_keep_original_status(status):
    # A fresh supervisor, a fresh direct child, and one uncollected descendant.
    # Start both processes with an empty environment and no standard input.
    owner = """
import runpy,sys
run=runpy.run_path(sys.argv[1])["run"]
child="import os,sys; os._exit(int(sys.argv[1]) if os.fork() else 12)"
raise SystemExit(run([sys.executable,"-IB","-c",child,sys.argv[2]],{}))
"""
    proc = subprocess.run(
        [sys.executable, "-IB", "-c", owner, reap.__file__, str(status)],
        env={},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=15,
    )
    assert proc.returncode == status
    assert proc.stdout == b"REAPED 1\n"


@pytest.mark.parametrize("unexpected", ([], ["other"], ["public", "extra"]))
def test_supervisor_rejects_other_commands(unexpected):
    proc = subprocess.run(
        [sys.executable, "-IB", reap.__file__, *unexpected],
        env={},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=15,
    )
    assert proc.returncode == 2
    assert not proc.stdout


def test_replay_only_dispatches_read_only_checks_at_fixed_revisions():
    assert len(archive.TABLE) == 18
    for revision, entry, mode, paths in archive.TABLE.values():
        assert len(revision) == 40 and int(revision, 16)
        assert entry in {"lab.sh", "paired.sh", "release.sh", "upstream.sh", "recheck.sh"}
        assert mode == "audit" or mode.endswith("-audit")
        assert paths and not any(p.startswith("/") for p in paths)
