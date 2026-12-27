"""Independent clients, authority, source, minimum and checkpoint invariants."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

import cairn
from cairn.binding import load
from cairn.dsh_detail import DetailRequest, read_detail
from cairn.dsh_recall import Recall, recall
from cairn.errors import CairnError
from cairn.git import commit as head
from cairn.git import git
from cairn.guided import GuidedHistory, search
from cairn.safety import canonical
from cairn.service import MemoryService
from cloud.codex.p18.questions import LIMIT
from tests.integration.p17_product import cli
from tests.integration.support import approve, modify
from tests.integration.support import create as proposal

sys.path.append("/ops")
import workflow  # noqa: E402
from discovery import INPUT, bind, commit, create, index  # noqa: E402
from line import TEST, public_case, target_for  # noqa: E402
from materials import verify  # noqa: E402

SOURCE = "src/ledger.py"
OTHER = "src/other.py"
CHECK = b"def test_entry():\n    assert True\n"


def fresh(repo, cfg, request, previous=None, error=None):
    command = [sys.executable, "-IB", "-m", "cairn.guided", "--config", cfg]
    if previous is not None:
        command.extend(["--previous", previous])
    run = subprocess.run(
        command, cwd=repo, input=canonical(request), capture_output=True, timeout=40
    )
    if error:
        assert run.returncode == 1 and not run.stdout
        assert json.loads(run.stderr)["error_code"] == error
        return None
    assert run.returncode == 0 and not run.stderr
    visible = json.loads(run.stdout)
    assert canonical(visible) + b"\n" == run.stdout
    assert len(run.stdout.rstrip()) <= request.max_bytes
    assert set(visible) <= {
        "ranking",
        "evidence",
        "minimum",
        "partial",
        "entries",
        "degraded",
        "rules",
        "links",
        "wiki",
        "more",
    }
    return visible


@pytest.fixture
def project(tmp_path):
    assert Path(cairn.__file__).resolve().is_relative_to(sys.prefix)
    repo, cfg = tmp_path / "shop", tmp_path / "cfg"
    create(
        repo,
        {
            SOURCE: b"def lookup_receipt(): return 1\n",
            OTHER: b"def archive_database(): return 2\n",
            "design.md": b"Keep the batch ID on retry.\n",
            TEST: CHECK,
        },
    )
    bind(tmp_path, repo, cfg, "shop")
    commit(repo, "Bind example")
    index(repo, cfg)
    return repo, cfg, MemoryService(load(cfg))


def request(**opts):
    return Recall.model_validate(
        dict(task="查找回执", details=True, max_bytes=3160, minimum=[target_for(CHECK)]) | opts
    )


def test_authority(project):
    repo, cfg, service = project
    constraint = proposal(
        service, "rule", conditions=["Retry only."], exceptions=["Never after settlement."]
    )
    rule = approve(service, service.capture(constraint))
    initial = service.read().view.records[rule]
    note = proposal(
        service,
        "lesson",
        "LESSON",
        title="Lookup receipt",
        body="Read a receipt first.",
        conditions=["After a loss."],
    )
    cli(repo, cfg, "capture", "-", payload=note.model_dump(mode="json"), discard=True)
    recovered = cli(repo, cfg, "change-get", "lesson")
    assert recovered["durability"] == "COMMITTED"
    assert cli(repo, cfg, "capture", "-", payload=note.model_dump(mode="json")) == recovered
    receipt = service.capture(
        modify(service, initial, "pending", body="Replace previous policy.")
    )
    assert receipt.proposal_ids
    view = fresh(repo, cfg, request())
    assert len(view["rules"]) == 1 and "Replace previous policy." not in str(view)
    (rule,) = view["rules"]
    assert rule["text"] == initial.body and rule["conditions"] == list(initial.conditions)
    assert rule["exceptions"] == list(initial.exceptions)
    assert [e["kind"] for e in view["evidence"]][:2] == ["LESSON", "IMPLEMENTATION_FACT"]
    assert view["minimum"][0]["status"] == "NOT_RUN"
    assert not fresh(repo, cfg, request(entry_limit=0))["evidence"]
    fresh(repo, cfg, request(max_bytes=512), error="MANDATORY_CONTEXT_OVERFLOW")
    (repo / "design.md").write_text("A different policy.\n")
    fresh(repo, cfg, request(), error="SOURCE_UNVERIFIED")
    fresh(repo, cfg, request(intents=["lookup_receipt"]), error="SOURCE_UNVERIFIED")
    commit(repo, "Revise rule source")
    fresh(repo, cfg, request(), error="SOURCE_UNVERIFIED")
    assert cli(repo, cfg, "change-get", "lesson") == recovered


def test_competing_proposals_stop(project):
    repo, cfg, service = project
    rid = approve(service, service.capture(proposal(service, "rule")))
    initial = service.read().view.records[rid]
    for i in (1, 2):
        item = modify(service, initial, f"proposal{i}", body=f"Conflicting draft {i}.")
        assert service.capture(item).proposal_ids
    fresh(repo, cfg, request(), error="MEMORY_NOT_READY")


def test_scope_and_stale(project):
    repo, cfg, service = project
    rid = approve(
        service, service.capture(proposal(service, "rule", scope={"paths": [SOURCE]}))
    )
    fresh(repo, cfg, request(), error="MEMORY_NOT_READY")
    selected = request(scope={"paths": [SOURCE]})
    host = search(service, selected, repo)
    assert [r["id"] for r in host["memory"]["rules"]] == [rid]
    assert host["display"] == fresh(repo, cfg, selected)
    (record,) = host["memory"]["evidence"]
    assert record["title"] == SOURCE
    detail = DetailRequest(
        id=record["id"],
        version=record["version"],
        scope=selected.scope,
        snapshot=host["memory"]["snapshot"],
        revision=host["memory"]["revision"],
    )
    body = read_detail(service, detail, repo)
    assert not body["authority"] and "lookup_receipt" in body["text"]
    other = request(scope={"paths": [OTHER]})
    view = fresh(repo, cfg, other)
    assert not view["rules"] and SOURCE not in str(view)
    with pytest.raises(CairnError, match="NOT_FOUND"):
        read_detail(service, detail.model_copy(update={"scope": other.scope}), repo)
    explicit = request(scope={"paths": [SOURCE]}, intents=["foreignUnmatchedIdentifier"])
    actual = fresh(repo, cfg, explicit)
    assert (
        not actual["evidence"]
        and actual
        == recall(service, explicit, repo, retrieval="lexical", host_json=True)["display"]
    )
    fresh(repo, cfg, explicit, previous=head(repo), error="INVALID_REQUEST")
    (repo / SOURCE).write_text("def replacement(): pass\n")
    (repo / TEST).write_bytes(CHECK + b"\n")
    # An exact-snapshot fact is already ineligible on a dirty tree. The
    # independent, unmodified design rule must still be enforced.
    dirty = fresh(repo, cfg, selected)
    assert not dirty["evidence"] and "lookup_receipt" not in str(dirty)
    assert dirty["rules"] == host["display"]["rules"]
    assert dirty["minimum"][0]["action"] == "REVIEW_SOURCE"
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        read_detail(service, detail, repo)
    commit(repo, "Change both source and required check")
    view = fresh(repo, cfg, selected)
    assert not view["evidence"] and view["minimum"][0]["action"] == "REVIEW_SOURCE"
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        read_detail(service, detail, repo)
    index(repo, cfg)
    assert "lookup_receipt" not in str(fresh(repo, cfg, selected))


@pytest.mark.parametrize("race", ["source", "memory"])
def test_mutation_during_selection(project, monkeypatch, race):
    repo, _, service = project
    retrieve = GuidedHistory.retrieve

    def concurrent(self, text, scope):
        result = retrieve(self, text, scope)
        if race == "source":
            (repo / SOURCE).write_text("def other(): pass\n")
            commit(repo, "Simulated concurrent change")
        else:
            service.capture(proposal(service, "racing"))
        return result

    monkeypatch.setattr(GuidedHistory, "retrieve", concurrent)
    code = "VERSION_UNRESOLVED" if race == "source" else "REVISION_CONFLICT"
    with pytest.raises(CairnError, match=code):
        search(service, request(), repo)


def test_continuation(tmp_path):
    repo, cfg = tmp_path / "work", tmp_path / "cfg"
    create(repo, verify(INPUT, "sqlite"))
    bind(tmp_path, repo, cfg, "handoff")
    previous = None
    for stage, text in enumerate(workflow.TASKS, 1):
        check = public_case(stage)
        (repo / TEST).parent.mkdir(exist_ok=True)
        (repo / TEST).write_bytes(check)
        commit(repo, "Publish the current check")
        if previous:
            index(repo, cfg, "sqlite_utils")
            for arm, limit in LIMIT.items():
                req = request(
                    task=text,
                    max_bytes=limit,
                    minimum=[target_for(check)] if arm == "B" else [],
                )
                view = fresh(repo, cfg, req, previous)
                assert workflow.PATH not in text
                assert view["evidence"][0]["title"] == workflow.PATH
                if arm == "B":
                    assert view["minimum"][0]["action"] == "RUN"
                outside = req.model_copy(
                    update={"scope": request(scope={"paths": ["sqlite_utils/cli.py"]}).scope}
                )
                assert workflow.PATH not in str(fresh(repo, cfg, outside, previous))
        (repo / workflow.PATH).write_bytes(workflow.solution(stage))
        commit(repo, text)
        if previous:
            fresh(repo, cfg, request(), previous, error="VERSION_UNRESOLVED")
        previous = head(repo)
    assert not git(repo, "status", "--porcelain")
    (repo / workflow.PATH).write_bytes(workflow.solution(4) + b"\n")
    fresh(repo, cfg, request(), previous, error="VERSION_UNRESOLVED")
    commit(repo, "Prior path changed since the delivery")
    fresh(repo, cfg, request(), previous, error="VERSION_UNRESOLVED")
    fresh(repo, cfg, request(), "HEAD", error="VERSION_UNRESOLVED")
