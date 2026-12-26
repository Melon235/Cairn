"""No database required. Validate the import scope and Git source boundaries."""

import pytest

from cairn.binding import bind
from cairn.code import source_digest, source_digests
from cairn.errors import CairnError
from cairn.git import commit, git
from cairn.history_index import _inputs, _load, _location, _scope, build


@pytest.fixture
def bound(tmp_path, repo):
    return bind(tmp_path / "cfg", tmp_path / "private", repo, "shop", "dev")


@pytest.mark.parametrize(
    ("source", "tests", "depth"),
    [
        ("../app", "tests", 2),
        ("src", "src/t", 1),
        ("src/t", "src", 42),
        ("app", "t", 0),
        ("app", "t", 4097),
        ("app", "t", True),
    ],
)
def test_validate_before_reading_a_hint(bound, source, tests, depth):
    with pytest.raises((CairnError, ValueError)):
        build(bound, source, tests, depth)
    assert not _location(bound).exists()


def test_scope_is_bound_to_current_permission_and_import_options(bound):
    original = _scope(bound, "app", "tests", 2, False)
    for key in ("actor", "workspace_id", "project_id", "repo_root", "home"):
        alt = bound.model_copy(update={key: "different"})
        assert _scope(alt, "app", "tests", 2, False) != original
    assert _scope(bound, "app", "tests", 2, True) != original
    assert _scope(bound, "app", "tests", 3, False) != original
    assert _scope(bound, "app", "acceptance", 2, False) != original
    assert _scope(bound, "another", "tests", 2, False) != original


def test_unsafe_or_truncated_hints_are_not_loaded(bound):
    path = _location(bound)
    path.write_bytes(b"{}")
    path.chmod(0o644)
    assert not _load(bound, "0" * 64)
    path.chmod(0o600)
    assert not _load(bound, "0" * 64)
    path.write_bytes(b"[" * 4096)
    assert not _load(bound, "0" * 64)
    path.parent.chmod(0o750)
    assert not _load(bound, "0" * 64)


def test_batch_digest_checks_the_same_blobs_as_single_reads(repo):
    (repo / "src").mkdir()
    paths = {"src/money.py", "src/flow.py", "src/empty.py"}
    for name, body in zip(sorted(paths), ["", "def read(): pass", "x = 8"], strict=True):
        (repo / name).write_text(body)
    (repo / "src/link.py").symlink_to("money.py")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "Pin source files")
    head = commit(repo)
    assert source_digests(repo, head, paths | {"src/link.py", "src/missing.py"}) == {
        p: source_digest(repo, head, p) for p in paths
    }
    for p in ("src/link.py", "src/missing.py"):
        with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
            source_digest(repo, head, p)
    inputs = _inputs(repo, head, "src", "tests", 2)
    (repo / "src/money.py").write_text("x = 9")
    assert _inputs(repo, head, "src", "tests", 2) == inputs
    git(repo, "commit", "-qam", "Change source")
    assert _inputs(repo, commit(repo), "src", "tests", 2) != inputs
