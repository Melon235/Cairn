import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from conftest import vcs

from cairn.binding import bind, load
from cairn.code import snapshot, source_digest, verify_sources
from cairn.errors import CairnError
from cairn.models import Source
from cairn.safety import sha
from cairn.store import Store


def test_cas_race(tmp_path):
    store = Store(tmp_path / "store")
    first = store.publish(None, {"policy.json": b"{}"})
    ready = Barrier(2)

    def write(value):
        try:
            return store.publish(
                first,
                {"policy.json": value},
                lambda point: ready.wait(timeout=5) if point == "before_ref" else None,
            )
        except CairnError as e:
            return e.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(write, [b'{"v":1}', b'{"v":2}']))
    assert sorted(results) == sorted([store.head(), "REVISION_CONFLICT"])
    assert store.head() != first


@pytest.mark.parametrize(
    "path",
    [
        "../policy.json",
        "notes.md",
        "archives/a.json",
        "channels/workspaces/../records/a.md",
        ".git/config",
    ],
)
def test_reject_non_service_files(tmp_path, path):
    store = Store(tmp_path / "data")
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        store.publish(None, {path: b"{}"})
    assert not store.path.exists()


def test_secret_fails_before_git_object(tmp_path):
    store = Store(tmp_path / "data")
    with pytest.raises(CairnError, match="SECRET_DETECTED"):
        store.publish(None, {"policy.json": b'{"password":"simulated_value"}'})
    assert not store.path.exists()


def test_symlink_markers_and_repo_replacement(repo, tmp_path):
    (repo / ".cairn").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        bind(tmp_path / "config", tmp_path / "data", repo, "shop", "dev")
    assert not (tmp_path / "project.yaml").exists()
    (repo / ".cairn").unlink()
    bound = bind(tmp_path / "config", tmp_path / "data", repo, "shop", "dev")
    other = tmp_path / "other"
    vcs(repo, "clone", "-q", str(repo), str(other))
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        bind(tmp_path / "newconfig", tmp_path / "data", other, "shop", "dev")
    (repo / ".cairn" / "project.yaml").write_text("foreign")
    with pytest.raises(CairnError, match="PROJECT_NOT_BOUND"):
        bound.workspace()


def test_source_must_match_exact_git_blob(repo, tmp_path):
    head = vcs(repo, "rev-parse", "HEAD")
    expected = sha((repo / "design.md").read_bytes())
    (repo / "design.md").write_text("local draft")
    assert source_digest(repo, head, "design.md") == expected
    source = Source(
        repo="shop",
        code_commit=head,
        path="design.md",
        kind="design_document",
        source_id="source",
        content_sha256=expected,
    )
    verify_sources(repo, "shop", head, (source,))
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        verify_sources(
            repo, "shop", head, (source.model_copy(update={"content_sha256": "a" * 64}),)
        )
    (repo / "link").symlink_to(tmp_path)
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        snapshot(repo)
    vcs(repo, "add", "link")
    vcs(repo, "commit", "-qm", "link")
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        source_digest(repo, vcs(repo, "rev-parse", "HEAD"), "link")


def test_existing_config_private_and_unrelated_history(repo, tmp_path):
    config = tmp_path / "config"
    bound = bind(config, tmp_path / "home", repo, "shop", "dev")
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        bind(config, tmp_path / "home", repo, "shop", "other")
    config.chmod(0o644)
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        load(config)
    vcs(repo, "checkout", "-q", "--orphan", "new")
    vcs(repo, "commit", "-qm", "unrelated")
    with pytest.raises(CairnError, match="REBASE_REQUIRED"):
        bound.workspace()


def test_cli_round_trip(repo, tmp_path):
    command = [sys.executable, "-m", "cairn.cli", "--config", str(tmp_path / "cfg")]
    reply = json.loads(
        subprocess.check_output(
            [
                *command,
                "project",
                "bind",
                "--project",
                "demo",
                "--repo",
                str(repo),
                "--home",
                str(tmp_path / "data"),
                "--workspace",
                "w",
            ]
        )
    )
    status = json.loads(subprocess.check_output([*command, "status"]))
    assert status["memory_revision"] == reply["memory_revision"]
    assert status["project_id"] == "demo" and "repo_root" not in status
    err = subprocess.run(
        [
            *command,
            "project",
            "bind",
            "--project",
            "demo",
            "--workspace",
            "w",
            "--repo",
            str(repo),
        ],
        capture_output=True,
    )
    assert err.returncode == 1 and not err.stdout
    assert json.loads(err.stderr)["error_code"] == "SCOPE_DENIED"
    assert str(repo).encode() not in err.stderr


def test_no_git_discovery_in_parent_or_service_symlink(repo, tmp_path):
    store = Store(repo / "bad")
    store.path.mkdir(parents=True)
    with pytest.raises(CairnError):
        store.publish(None, {"policy.json": b"{}"})
    assert vcs(repo, "rev-list", "--count", "HEAD") == "1"
    good = Store(tmp_path / "data")
    rev = good.publish(None, {"policy.json": b"{}"})
    (good.path / "refs" / "heads" / "main").rename(tmp_path / "ref")
    (good.path / "refs" / "heads" / "main").symlink_to(tmp_path / "ref")
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        good.publish(rev, {"policy.json": b"{}"})
    assert (tmp_path / "ref").read_text().strip() == rev


def test_staged_and_unstaged_changes_do_not_cancel(repo):
    clean = snapshot(repo)
    design = repo / "design.md"
    initial = design.read_bytes()
    design.write_text("staged only")
    vcs(repo, "add", "design.md")
    staged = snapshot(repo)
    design.write_bytes(initial)
    undone = snapshot(repo)
    assert staged.dirty and undone.dirty
    assert len({x.fingerprint for x in [clean, staged, undone]}) == 3
    assert snapshot(repo).fingerprint == undone.fingerprint


def test_double_slash_cannot_disguise_repository_config(repo, tmp_path):
    from pathlib import Path

    cfg = Path("/" + str(repo)) / "cfg"
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        bind(cfg, tmp_path / "home", repo, "shop", "dev")
    assert not (repo / "cfg").exists()


@pytest.mark.parametrize("option", ["--assume-unchanged", "--skip-worktree"])
def test_unobservable_index_entries_are_refused(repo, option):
    vcs(repo, "update-index", option, "design.md")
    (repo / "design.md").write_text("changed")
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        snapshot(repo)


def test_unobservable_gitlink_is_refused(repo):
    vcs(
        repo,
        "update-index",
        "--add",
        "--cacheinfo",
        "160000",
        vcs(repo, "rev-parse", "HEAD"),
        "module",
    )
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        snapshot(repo)


def test_recover_interrupted_initial_bind(repo, tmp_path):
    home = tmp_path / "home"
    s = Store(home / "projects" / "shop")

    def interrupt(point):
        raise InterruptedError()

    with pytest.raises(InterruptedError):
        s.publish(None, {"project.json": b"{}"}, interrupt)
    bound = bind(tmp_path / "cfg", home, repo, "shop", "dev")
    assert bound.workspace().workspace_id == "dev"


def test_no_git_symlink_or_tree_as_source(repo, tmp_path):
    tree = vcs(repo, "rev-parse", "HEAD^{tree}")
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        source_digest(repo, tree, "design.md")
    (repo / ".git").rename(tmp_path / "metadata")
    (repo / ".git").symlink_to(tmp_path / "metadata", target_is_directory=True)
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        snapshot(repo)
