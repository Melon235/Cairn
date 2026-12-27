"""Compare bounded, installed retrieval results. Print only scores and public case IDs."""

import re
import sys
from pathlib import Path

import pytest

import cairn
from cairn.binding import load
from cairn.dsh_recall import Recall, recall
from cairn.git import git
from cairn.history_index.terms import expand
from cairn.safety import canonical, scan, sha
from cairn.service import MemoryService
from cloud.codex.p18.questions import LIMIT, ROOTS, cases, declaration
from tests.integration.p17_product import cli

sys.path.append("/ops")
from discovery import INPUT, bind, commit, create, index  # noqa: E402
from handoff import local_tree  # noqa: E402
from line import TEST, target_for  # noqa: E402
from materials import verify  # noqa: E402

PUBLIC = b"def test_entry():\n    assert 2 + 2 == 4\n"


def source_tree(root, project):
    repo, cfg = root / "work", root / "cfg"
    if project == "cairn":
        local_tree(repo)
    else:
        create(repo, verify(INPUT, project))
    bind(root, repo, cfg, project if project == "cairn" else "sample" + project)
    (repo / TEST).parent.mkdir(exist_ok=True)
    assert not (repo / TEST).exists()
    (repo / TEST).write_bytes(PUBLIC)
    commit(repo, "Public minimum and project marker")
    report = index(repo, cfg, ROOTS[project].split("/")[0])
    assert report["files"] == report["created"]
    assert not git(repo, "status", "--porcelain")
    return repo, cfg, report["memory_revision"]


def display(service, repo, method, request):
    if method == "guided":
        from cairn.guided import search

        result = search(service, request, repo)
    else:
        args = request if method == "plain" else expand(request)
        result = recall(service, args, repo, retrieval="lexical", host_json=True)
        assert result["retrieval"]["ordering"] == "NONE"
    view = result["display"]
    assert result["memory"]["snapshot"] == service.read().code.fingerprint
    assert len(canonical(view)) <= request.max_bytes
    scan(canonical(view))
    if request.minimum:
        (minimum,) = view["minimum"]
        assert minimum["status"] == "NOT_RUN" and minimum["action"] == "RUN"
        assert minimum["key"] == "must" and minimum["path"] == TEST
    else:
        assert "minimum" not in view
    assert not view["rules"] and not view["wiki"]
    return view


def grade(repo, view, path, locator):
    facts = [e for e in view["evidence"] if e["kind"] == "IMPLEMENTATION_FACT"]
    titles = [e["title"] for e in facts]
    assert len(titles) == len(set(titles)) and all((repo / p).is_file() for p in titles)
    rank = titles.index(path) + 1 if path in titles else 0
    visible = bool(
        rank
        and re.search(r"(?<![\w.])" + re.escape(locator) + r"(?!\d)", facts[rank - 1]["text"])
    )
    by = [len(canonical(e)) for e in facts]
    return (
        rank,
        int(visible),
        len(facts),
        len(canonical(view)),
        sum(by),
        sum(n for t, n in zip(titles, by, strict=True) if t != path),
    )


def measure(root, project, split, methods):
    assert Path(cairn.__file__).resolve().is_relative_to(sys.prefix)
    repo, cfg, revision = source_tree(root, project)
    service = MemoryService(load(cfg))
    for ordinal, row in cases().items():
        if (row["project"], row["split"]) != (project, split):
            continue
        target = declaration(repo, row)
        for arm, limit in LIMIT.items():
            req = Recall.model_validate(
                dict(
                    task=row["question"],
                    details=True,
                    max_bytes=limit,
                    minimum=[target_for(PUBLIC)] if arm == "B" else [],
                )
            )
            for method in methods:
                view = display(service, repo, method, req)
                score = grade(repo, view, row["path"], target)
                print("SCORE", ordinal, arm, method, *score, flush=True)
    assert sha((repo / TEST).read_bytes()) == sha(PUBLIC)
    assert cli(repo, cfg, "status")["committed_memory_revision"] == revision
    assert not git(repo, "status", "--porcelain")


@pytest.mark.parametrize("project", ROOTS)
def test_reference(tmp_path, project):
    measure(tmp_path, project, "development", ("plain", "terms"))


@pytest.mark.parametrize("project", ROOTS)
def test_candidate(tmp_path, project):
    measure(tmp_path, project, "development", ("guided",))


@pytest.mark.parametrize("project", ROOTS)
def test_review(tmp_path, project):
    measure(tmp_path, project, "review", ("plain", "terms", "guided"))
