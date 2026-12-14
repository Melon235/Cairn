import pytest
from conftest import vcs

from cairn.binding import bind, load
from cairn.code import snapshot
from cairn.errors import CairnError
from cairn.store import Store


def test_atomic_publish_and_snapshot(tmp_path):
    store = Store(tmp_path / "p")
    one = store.publish(None, {"project.json": b'{"id":"a"}'})
    two = store.publish(one, {"policy.json": b"{}"})
    assert store.read(one) == {"project.json": b'{"id":"a"}'}
    assert store.read(two) == {**store.read(one), "policy.json": b"{}"}
    with pytest.raises(CairnError, match="REVISION_CONFLICT"):
        store.publish(one, {"policy.json": b'{"v":2}'})
    assert store.head() == two


def test_binding_leaves_code_history_alone(repo, tmp_path):
    before = vcs(repo, "rev-parse", "HEAD")
    cfg = tmp_path / "local.json"
    bound = bind(cfg, tmp_path / "data", repo, "shop", "dev")
    assert bound.project_id == "shop"
    assert load(cfg) == bound
    assert vcs(repo, "rev-parse", "HEAD") == before
    assert not vcs(repo, "diff", "--cached")
    assert bound.workspace().base_code_commit == before
    assert bound.store.path.is_relative_to(tmp_path / "data")
    assert not snapshot(repo).dirty
    (repo / "scratch.py").write_text("first")
    first = snapshot(repo)
    (repo / "scratch.py").write_text("second")
    assert first.dirty and first.fingerprint != snapshot(repo).fingerprint
    (repo / "design.md").write_text("update")
    assert first.dirty_patch_sha256 != snapshot(repo).dirty_patch_sha256


def test_unpublished_commits_and_tree_ids_are_not_revisions(tmp_path):
    s = Store(tmp_path / "data")
    base = s.publish(None, {"project.json": b"{}"})

    def interrupt(point):
        assert point == "before_ref"
        raise InterruptedError()

    with pytest.raises(InterruptedError):
        s.publish(base, {"receipts/x.json": b"{}"}, interrupt)
    orphan = (
        vcs(s.path, "fsck", "--no-reflogs", "--unreachable")
        .split("unreachable commit ")[1]
        .splitlines()[0]
    )
    assert s.head() == base
    for oid in (orphan, vcs(s.path, "rev-parse", base + "^{tree}")):
        with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
            s.read(oid)
        with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
            s.introduced(oid, "receipts/x.json")


def test_bind_failure_untracked_symlink_has_no_side_effects(repo, tmp_path):
    cfg = tmp_path / "cfg"
    (repo / "untrusted").symlink_to(tmp_path / "outside")
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        bind(cfg, tmp_path / "home", repo, "shop", "dev")
    assert (
        not cfg.exists() and not (repo / ".cairn").exists() and not (tmp_path / "home").exists()
    )
    (repo / "untrusted").unlink()
    assert bind(cfg, tmp_path / "home", repo, "shop", "dev").workspace().state == "active"


def test_secrets_in_escaped_frontmatter_and_json(tmp_path):
    from cairn.safety import canonical

    value = canonical({"items": [{"text": 'example password="simulated_value"'}]})
    for data in (value, b"---\n" + value + b"\n---\nbody"):
        with pytest.raises(CairnError, match="SECRET_DETECTED"):
            Store(tmp_path / "data").publish(None, {"policy.json": data})
    assert not (tmp_path / "data").exists()
