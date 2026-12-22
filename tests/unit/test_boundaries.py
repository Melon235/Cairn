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


def test_batched_source_check_matches_original_at_both_commits(repo, monkeypatch):
    from cairn import pages
    from cairn.code import source_digests
    from cairn.safety import MAX_FILE

    names = [f"src/spaced name-{i}.txt" for i in range(260)]
    (repo / "src").mkdir()
    for i, path in enumerate(names):
        (repo / path).write_bytes(b"\0\n" * i)
    (repo / names[-1]).chmod(0o700)
    (repo / "src/link").symlink_to("spaced name-0.txt")
    (repo / "src/huge").write_bytes(b"x" * (MAX_FILE + 1))
    vcs(repo, "add", "src")
    vcs(repo, "commit", "-qm", "test corpus")
    before = vcs(repo, "rev-parse", "HEAD")
    expected = {name: sha((repo / name).read_bytes()) for name in names}
    paths = {*names, "src/absent", "src/link", "src/huge", "src"}
    assert source_digests(repo, before, paths) == expected
    with pytest.raises(CairnError):
        source_digests(repo, vcs(repo, "rev-parse", "HEAD^{tree}"), paths)
    (repo / names[0]).unlink()
    (repo / names[1]).write_text("changed")
    (repo / names[2]).unlink()
    (repo / names[2]).symlink_to("spaced name-3.txt")
    vcs(repo, "commit", "-qam", "delete, change and replace")
    after = vcs(repo, "rev-parse", "HEAD")
    sources = [
        Source(
            repo="shop",
            source_id="src",
            kind="design_document",
            code_commit=before,
            path=path,
            content_sha256=value,
        )
        for path, value in expected.items()
    ]
    single = pages.source_checker(repo, "shop", after)
    flags = [single(s) for s in sources[:4]]
    assert flags == [False, False, False, True]
    # Both code versions have enough paths to use the same prefetched view.
    monkeypatch.setattr(
        pages, "source_digest", lambda *a: pytest.fail("unexpected direct call")
    )
    matches = pages.source_checker(repo, "shop", after, sources=sources)
    assert [matches(s) for s in sources] == flags + [True] * (len(names) - len(flags))
    assert not matches(sources[-1].model_copy(update={"repo": "another"}))
    assert not matches(sources[1].model_copy(update={"content_sha256": sha(b"changed")}))


def test_batch_never_uses_unverified_output_or_cross_request_cache(repo, monkeypatch):
    from cairn import code, pages

    paths = {f"missing-{i}" for i in range(10)}
    head = vcs(repo, "rev-parse", "HEAD")
    sources = [
        Source(
            repo="shop",
            source_id="src",
            kind="code",
            code_commit=head,
            path=path,
            content_sha256=sha((repo / "design.md").read_bytes()),
        )
        for path in ("design.md", *paths)
    ]

    def unavailable(*args):
        raise CairnError("SOURCE_UNVERIFIED")

    monkeypatch.setattr(pages, "source_digests", unavailable)
    verified = pages.source_checker(repo, "shop", head, sources=sources)
    assert verified(sources[0]) and not verified(sources[1])
    monkeypatch.setattr(pages, "source_digest", unavailable)
    cold = pages.source_checker(repo, "shop", head, sources=sources)
    assert not cold(sources[0])
    monkeypatch.setattr(code, "git", lambda *args, **kwargs: b"mismatched blob\n")
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        list(code.read_blobs(repo, {"design.md": (head, 1)}))
