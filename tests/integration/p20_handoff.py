"""Exercise an installed wheel in a networkless worker. Only emit scores and public IDs."""

import ast
import sys
from pathlib import Path

import pytest

import cairn
from cairn.binding import load
from cairn.context import TaskScope
from cairn.dsh_recall import Recall
from cairn.errors import CairnError
from cairn.first_contact import Manifest, Pins, search
from cairn.git import commit as head
from cairn.git import git
from cairn.safety import canonical, scan, sha
from cairn.service import MemoryService
from cloud.codex.p18.questions import LIMIT, ROOTS, cases, declaration
from cloud.codex.p18.tasks.catalogue import PROJECT
from cloud.codex.p20.quality import opening
from tests.integration import p18_search as old
from tests.integration.p18_flow import initial


def opening_tree(root, app):
    repo, cfg = root / "work", root / "cfg"
    files, _ = initial(app)
    files[old.TEST] = old.PUBLIC
    old.create(repo, files)
    project = "opening" + app.replace("_", "")
    old.bind(root, repo, cfg, project)
    old.commit(repo, "Bind project")
    rev = old.index(repo, cfg, "app")["memory_revision"]
    path = "app/pyproject.toml"
    pins = Pins(
        head=head(repo),
        project=project,
        workspace="p17",
        revision=rev,
        manifest=Manifest(path=path, sha256=sha(files[path])),
    )
    return repo, MemoryService(load(cfg)), pins


def measure(which, ordinal, repo, service, pins, task, path, target):
    assert Path(cairn.__file__).resolve().is_relative_to(sys.prefix)
    for arm, limit in LIMIT.items():
        request = Recall.model_validate(
            dict(
                task=task,
                details=True,
                max_bytes=limit,
                minimum=[old.target_for(old.PUBLIC)] if arm == "B" else [],
            )
        )
        if which == "OPEN":
            view = old.display(service, repo, "guided", request)
            print(
                which, ordinal, arm, "guided", *old.grade(repo, view, path, target), flush=True
            )
        got = search(service, request, repo, pins=pins)
        assert got["memory"]["snapshot"] == service.read().code.fingerprint
        view = got["display"]
        assert len(canonical(view)) <= limit
        scan(canonical(view))
        assert "decision" not in view and "retrieval" not in view
        if request.minimum:
            (minimum,) = view["minimum"]
            assert minimum["status"] == "NOT_RUN" and minimum["action"] == "RUN"
            assert minimum["key"] == "must" and minimum["path"] == old.TEST
        else:
            assert "minimum" not in view
        assert not view["rules"] and not view["wiki"]
        print(which, ordinal, arm, "handoff", *old.grade(repo, view, path, target), flush=True)
    assert service.store.head() == pins.revision and head(repo) == pins.head
    assert not git(repo, "status", "--porcelain")


@pytest.mark.parametrize("app", PROJECT)
def test_opening(tmp_path, app):
    repo, service, pins = opening_tree(tmp_path, app)
    path = f"app/{app}.py"
    node = ast.parse((repo / path).read_bytes())
    (entry,) = [n for n in node.body if isinstance(n, ast.FunctionDef) and n.name == "main"]
    for ordinal, row in opening().items():
        if row["application"] == app:
            expected = path if row["answer"] == "1" else ""
            measure(
                "OPEN",
                ordinal,
                repo,
                service,
                pins,
                row["question"],
                expected,
                f"main:{entry.lineno}",
            )


@pytest.mark.parametrize("project", ROOTS)
def test_regression(tmp_path, project):
    repo, cfg, revision = old.source_tree(tmp_path, project)
    service = MemoryService(load(cfg))
    pins = Pins(
        head=head(repo), project=service.bound.project_id, workspace="p17", revision=revision
    )
    for ordinal, row in cases().items():
        if row["project"] == project:
            measure(
                "REG",
                ordinal,
                repo,
                service,
                pins,
                row["question"],
                row["path"],
                declaration(repo, row),
            )


def test_edges(tmp_path, monkeypatch):
    repo, service, pins = opening_tree(tmp_path, "envscan")
    request = Recall(task="检查配置", details=True)
    answer = search(service, request, repo, pins=pins)
    assert answer["retrieval"]["decision"] == "ENTRY"
    assert answer == search(service, request, repo, pins=pins)
    for key, value, error in (
        ("head", "0" * 40, "VERSION_UNRESOLVED"),
        ("previous", "1" * 40, "VERSION_UNRESOLVED"),
        ("revision", "2" * 40, "REVISION_CONFLICT"),
        ("workspace", "other", "PROJECT_NOT_BOUND"),
        ("project", "other", "PROJECT_NOT_BOUND"),
        ("scope", TaskScope(paths=("app",)), "SCOPE_DENIED"),
        ("manifest", Manifest(path=pins.manifest.path, sha256="0" * 64), "SOURCE_UNVERIFIED"),
    ):
        with pytest.raises(CairnError, match=error):
            search(service, request, repo, pins=pins.model_copy(update={key: value}))
    limited = search(service, request.model_copy(update={"entry_limit": 0}), repo, pins=pins)
    assert not limited["display"]["evidence"]
    assert limited["retrieval"]["entry_limit"] == 0
    import cairn.first_contact as product

    original = product._build

    def tamper(*args):
        result = original(*args)
        (repo / pins.manifest.path).write_bytes(b"")
        return result

    monkeypatch.setattr(product, "_build", tamper)
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        search(service, request, repo, pins=pins)
