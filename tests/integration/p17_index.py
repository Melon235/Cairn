"""Evidence, concurrency, fault and equivalence cases for the installed history importer."""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import pytest

from cairn import dsh_history, history_index, mutations
from cairn.binding import bind
from cairn.changes import ChangeRequest, Operation
from cairn.errors import CairnError
from cairn.git import git
from cairn.history_index import _location, build, writer
from cairn.safety import canonical, digest
from cairn.views import receipts

from .support import create


@pytest.fixture
def project(service, repo):
    (repo / "src").mkdir()
    (repo / "tests").mkdir()
    (repo / "src/partial.py").write_text("def price(): return 1\n")
    (repo / "src/item.py").write_text("class Item: pass\n")
    (repo / "tests/test_item.py").write_text("def test_item(): pass\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "A small catalogue")
    return service


def request(owner):
    state = owner.read()
    history = dsh_history.collect(
        owner.bound.repo, "shop", state.code.head_commit, "src", "tests", 1800
    )
    key = "history-" + digest(
        ["dev", state.code.fingerprint, state.revision, [digest(d) for d in history.drafts]]
    )
    return ChangeRequest(
        change_id=key,
        idempotency_key=key,
        project_id="shop",
        workspace_id="dev",
        expected_memory_revision=state.revision,
        code_snapshot=state.code,
        summary="Import",
        operations=tuple(Operation(op="create", record=d) for d in history.drafts),
    )


def test_batch_matches_original_receipt_and_bytes(project, monkeypatch):
    owner = writer._HistoryWriter(project.bound)
    req = request(owner)
    state = owner.read()
    # Control just the nondeterministic envelope fields to compare every output byte.
    for module in (mutations, writer):
        monkeypatch.setattr(module, "now", lambda: "2026-01-01T00:00:00+00:00")
    ids = [UUID(int=n) for n in range(1, 5)]
    monkeypatch.setattr(mutations, "uuid4", iter(ids).__next__)
    original = mutations.capture_files(owner.bound, req, state.view, state.code, state.files)
    it = iter(ids)
    for module in (mutations, writer):
        monkeypatch.setattr(module, "uuid4", it.__next__)
    assert owner._facts(req, state.view, state.code) == original


def test_cannot_turn_the_batch_into_a_credential_for_general_capture(project):
    owner = writer._HistoryWriter(project.bound)
    original = request(owner)
    revision = owner.store.head()
    for patch in [
        dict(project_id="other"),
        dict(change_id="history-altered", idempotency_key="history-altered"),
        dict(workspace_id="other"),
        dict(
            operations=[
                dict(op="create", record=original.operations[0].record, publish_to="main")
            ]
        ),
        dict(operations=[original.operations[0]] * 2),
        dict(changed_paths=["made-up.py"]),
        dict(operations=create(project).operations),
    ]:
        with pytest.raises(CairnError):
            owner.capture(ChangeRequest.model_validate({**original.model_dump(), **patch}))
    for patch in [
        dict(code_commit="a" * 40),
        dict(repo="elsewhere"),
        dict(content_sha256="0" * 64),
    ]:
        data = original.model_dump()
        data["operations"][0]["record"]["sources"][0].update(patch)
        with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
            owner.capture(ChangeRequest.model_validate(data))
    assert owner.store.head() == revision


@pytest.mark.parametrize(
    "cut", ["before_ref", "after_ref", "before_pg_commit", "after_pg_commit"]
)
def test_interruption_cannot_duplicate_facts(project, cut):
    def fault(point):
        if point == cut:
            raise InterruptedError

    project.repair()
    with pytest.raises(InterruptedError):
        dsh_history.publish(
            writer._HistoryWriter(project.bound, fault=fault), "src", "tests", 1800
        )
    assert not _location(project.bound).exists()
    repaired = build(project.bound, "src")
    assert repaired["created"] == (2 if cut == "before_ref" else 0)
    state = project.read()
    assert len(receipts(state.files)) == 1 and len(state.view.records) == 2
    assert build(project.bound, "src")["reused"]


def test_installed_cache_cli_config_revision_and_no_credentials(project, tmp_path):
    def run(*args):
        proc = subprocess.run(
            [
                sys.executable,
                "-IBm",
                "cairn.history_index",
                "--config",
                tmp_path / "cfg",
                "--source-root",
                "src",
                *args,
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )
        return json.loads(proc.stdout)

    cold, warm = run(), run()
    assert cold["created"] == 2 and not cold["reused"]
    assert warm == {**cold, "created": 0, "receipts": [], "reused": True}
    assert run("--refresh") == {**warm, "reused": False}
    path = _location(project.bound)
    assert not path.stat().st_mode & 0o077
    for item in ["partial.py", "price", "Item", "shop", str(tmp_path), "rcpt-"]:
        assert item not in path.read_text()
    assert not run("--commits", "1")["reused"]
    assert run("--commits", "1")["reused"]
    assert not run("--commits", "1", "--package-tests")["reused"]
    receipt = project.capture(create(project, key="disjoint", kind="IMPLEMENTATION_FACT"))
    current = run("--commits", "1", "--package-tests")
    assert current["reused"] and current["memory_revision"] == receipt.memory_revision


def test_delete_rename_package_tests_and_version_change(project, repo, monkeypatch):
    first = build(project.bound, "src")
    (repo / "src/partial.py").rename(repo / "src/other.py")
    (repo / "src/item.py").unlink()
    (repo / "src/test_nested.py").write_text("def test_child(): pass\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Reshape catalogue")
    second = build(project.bound, "src", package_tests=True)
    assert second["files"] == second["created"] == 1 and not second["reused"]
    assert first["facts_sha256"] != second["facts_sha256"]
    state = project.read()
    (active,) = state.view.applicable(state.code).values()
    assert active.title == "src/other.py"
    expected = dsh_history.publish(project, "src", "tests", 1800, package_tests=True)
    assert build(project.bound, "src", package_tests=True) == {**expected, "reused": True}
    monkeypatch.setattr(history_index, "_FORMAT", 2)
    assert build(project.bound, "src", package_tests=True) == {**expected, "reused": False}


def test_invalid_or_replaced_hint_only_triggers_full_recompute(project, tmp_path):
    build(project.bound, "src")
    path = _location(project.bound)
    expected = build(project.bound, "src")
    (original,) = json.loads(path.read_bytes())["entries"]
    # Even a valid checksum cannot substitute a fabricated fact set for published records.
    forged = {**original, "summary": {**original["summary"], "files": 1}}
    forged["checksum"] = digest([forged["scope"], forged["inputs"], forged["summary"]])
    for damaged in (
        b"{",
        b"0" * 8193,
        canonical({"entries": [forged]}),
        canonical({"entries": [{**original, "inputs": "a" * 64}]}),
    ):
        path.write_bytes(damaged)
        assert build(project.bound, "src") == {**expected, "reused": False}
        assert build(project.bound, "src") == expected
    other = tmp_path / "other"
    other.write_bytes(b"private")
    path.unlink()
    path.symlink_to(other)
    assert build(project.bound, "src") == {**expected, "reused": False}
    assert other.read_bytes() == b"private" and path.is_symlink()


def test_bad_projection_or_dirty_tree_must_not_hit(project, repo):
    result = build(project.bound, "src")
    with project.db.connection() as conn:
        conn.execute("DELETE FROM cairn_v1.records WHERE store_id=%s", (project.db.store_id,))
    with pytest.raises(CairnError, match="MEMORY_NOT_READY"):
        build(project.bound, "src")
    project.repair()
    assert build(project.bound, "src")["reused"]
    (repo / "src/item.py").write_text("changed")
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        build(project.bound, "src")
    assert project.store.head() == result["memory_revision"]


def test_checkout_change_during_hit_is_detected(project, repo, monkeypatch):
    first = build(project.bound, "src")
    original = history_index._inputs

    def racing(*args):
        fingerprints = original(*args)
        (repo / "new_file.py").write_text("value = 0")
        return fingerprints

    monkeypatch.setattr(history_index, "_inputs", racing)
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        build(project.bound, "src")
    assert project.store.head() == first["memory_revision"]


def test_workspace_or_store_cannot_borrow_another_summary(project, tmp_path, repo):
    original = build(project.bound, "src")
    for tag, home in [("neighbor", tmp_path / "home"), ("dev", tmp_path / "new")]:
        binding = bind(tmp_path / tag, home, repo, "shop", tag)
        _location(binding).write_bytes(_location(project.bound).read_bytes())
        report = build(binding, "src")
        assert not report["reused"] and report["created"] == 2
        assert report["memory_revision"] != original["memory_revision"]
        assert build(binding, "src")["reused"]


def test_parallel_publication_cannot_advance_twice(project):
    def enter(_):
        try:
            return build(project.bound, "src")
        except CairnError as error:
            assert error.code in {"REVISION_CONFLICT", "IDEMPOTENCY_KEY_REUSED"}
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        outputs = list(pool.map(enter, range(2)))
    assert sum(item["created"] for item in outputs if item) == 2
    state = project.read()
    assert len(state.view.records) == 2 and len(receipts(state.files)) == 1
    assert build(project.bound, "src")["reused"]


def test_interrupted_large_import_only_writes_the_missing_batch(project, repo):
    for n in range(31):
        (repo / f"src/mod{n}.py").write_text(f"def amount_{n}(): return {n}\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "Cross the per-capture limit")
    project.repair()

    def crash(point):
        if point == "after_ref":
            raise InterruptedError

    with pytest.raises(InterruptedError):
        dsh_history.publish(
            writer._HistoryWriter(project.bound, fault=crash), "src", "tests", 1800
        )
    first = project.read()
    (receipt,) = receipts(first.files)
    assert len(receipt.accepted_ids) == len(first.view.records) == 32
    report = build(project.bound, "src")
    assert report["files"] == 33 and report["created"] == len(report["receipts"]) == 1
    final = project.read()
    assert len(receipts(final.files)) == 2
    assert len(final.view.records) == 33
    assert set(receipt.accepted_ids) <= final.view.records.keys()
    assert build(project.bound, "src")["reused"]


def test_stale_or_unrelated_memory_cannot_give_a_hit(project):
    build(project.bound, "src")
    path = _location(project.bound)
    data = json.loads(path.read_bytes())
    (entry,) = data["entries"]
    entry["summary"]["memory_revision"] = "f" * 40
    entry["checksum"] = digest([entry["scope"], entry["inputs"], entry["summary"]])
    path.write_bytes(canonical(data))
    full = build(project.bound, "src")
    assert not full["reused"] and full["created"] == 0
    assert full["memory_revision"] == project.store.head()


def test_fault_on_hint_write_cannot_undo_accepted_facts(project, monkeypatch):
    def fault(*args):
        raise OSError

    monkeypatch.setattr(history_index, "atomic_write", fault)
    first = build(project.bound, "src")
    assert first["created"] == 2
    assert not _location(project.bound).exists()
    second = build(project.bound, "src")
    assert second == {**first, "created": 0, "receipts": []}
    assert len(project.read().view.records) == 2


@pytest.mark.parametrize(
    "cut", ["before_ref", "after_ref", "before_pg_commit", "after_pg_commit"]
)
def test_indexer_kill_and_new_installed_process(project, repo, tmp_path, cut):
    """No cleanup handlers or shared Python objects survive a hard process exit."""
    import signal

    for n in range(31):
        (repo / f"src/part{n}.py").write_text(f"def part_{n}(): return {n}\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "Interrupt a two-batch index")
    project.repair()
    cfg = tmp_path / "cfg"
    child = """
import os,signal,sys
from cairn import dsh_history
from cairn.binding import load
from cairn.history_index.writer import _HistoryWriter
from pathlib import Path

def interrupt(point):
    if point==sys.argv[2]:
        os.kill(os.getpid(),signal.SIGKILL)

dsh_history.publish(_HistoryWriter(load(Path(sys.argv[1])),fault=interrupt),"src","tests",1800)
"""
    exited = subprocess.run(
        [sys.executable, "-IBc", child, cfg, cut],
        cwd=repo,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        timeout=60,
    )
    assert exited.returncode == -signal.SIGKILL
    assert not _location(project.bound).exists()

    # First access after the kill is a new client, including any necessary DB repair.
    def restore():
        result = subprocess.run(
            [
                sys.executable,
                "-IBm",
                "cairn.history_index",
                "--config",
                cfg,
                "--source-root",
                "src",
            ],
            cwd=repo,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            timeout=60,
        )
        return json.loads(result.stdout)

    resumed = restore()
    assert resumed["created"] == (33 if cut == "before_ref" else 1)
    warm = restore()
    assert warm == {**resumed, "created": 0, "receipts": [], "reused": True}
    final = project.read()
    logged = receipts(final.files)
    assert sorted(len(r.accepted_ids) for r in logged) == [1, 32]
    assert len(final.view.records) == 33 and {
        key for row in logged for key in row.accepted_ids
    } == set(final.view.records)
