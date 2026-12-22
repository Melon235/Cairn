"""A plan belongs to a lesson. Observations belong to a single receipt."""

import asyncio
import json

import pytest
from mcp import Client
from pydantic import ValidationError

from cairn.archives import Archives
from cairn.binding import bind
from cairn.code import source_digest
from cairn.context import ContextRequest, GetRequest, MemoryQuery, QueryService
from cairn.errors import CairnError
from cairn.evidence import sync
from cairn.git import commit, git
from cairn.safety import canonical
from cairn.service import MemoryService
from tests.contract.test_verification import planned

from .support import approve, create, modify, request
from .test_index import adapter as adapter
from .test_mcp import invoke, server


@pytest.fixture
def lesson(repo):
    (repo / "import.py").write_text("def retry(key): return key\n")
    (repo / "test_import.py").write_text(
        "from importlib import import_module\n"
        "def test_retry():\n    assert import_module('import').retry('batch') == 'batch'\n"
    )
    git(repo, "add", "import.py", "test_import.py")
    git(repo, "commit", "-qm", "Prior retry test")
    data = planned()
    for source in data["sources"]:
        source.update(
            code_commit=commit(repo),
            content_sha256=source_digest(repo, commit(repo), source["path"]),
        )
    data.update(
        conditions=["retry"], exceptions=["empty request"], scope=dict(modules=["import"])
    )
    return data


@pytest.fixture
def published(service, lesson):
    (mid,) = service.capture(create(service, "seed", **lesson)).accepted_ids
    return service.read().view.records[mid]


def review(record, *results):
    return dict(
        memory_id=record.memory_id, record_version=record.record_version, results=results
    )


def observed(**kwargs):
    return {
        "check_id": "retry",
        "status": "PASSED",
        "note": "Single replay case",
        "evidence_id": "run",
        **kwargs,
    }


def closure(service, item, key="closure", **kwargs):
    return request(
        service,
        key,
        noop_reason="No knowledge edit.",
        **{
            "test_evidence": [item.sources[1].model_copy(update={"source_id": "run"})],
            "lesson_reviews": [review(item, observed())],
            **kwargs,
        },
    )


def test_one_review_preserves_notes_fills_omissions_and_survives_archive(
    service, published, repo, tmp_path
):
    req = closure(service, published)
    result = service.capture(req)
    assert (
        result.test_validation == "client_reported"
        and result.knowledge_effect == "NO_KNOWLEDGE_CHANGE"
    )
    assert result == service.change_get("closure") == service.capture(req)
    r = result.lesson_reviews[0]
    assert r.memory_id == published.memory_id and r.record_version == published.record_version
    assert r.results[0].model_dump() == observed()
    assert (r.results[1].check_id, r.results[1].status) == ("restart", "NOT_RUN")
    assert service.read().view.records[published.memory_id] == published
    with pytest.raises(CairnError, match="IDEMPOTENCY_KEY_REUSED"):
        service.capture(
            closure(
                service,
                published,
                lesson_reviews=[review(published, observed(status="FAILED"))],
            )
        )
    arch = Archives(service)
    aid = arch.create("manual")["archive_id"]
    assert arch.verify(aid)["status"] == "VERIFIED"
    dest = tmp_path / "new-store"
    assert arch.restore(aid, dest)["semantic_index"] == "REBUILD_REQUIRED"
    restored = MemoryService(bind(tmp_path / "new-cfg", dest, repo, "shop", "dev"))
    restored.repair()
    saved = restored.change_get("closure")
    assert (
        saved.receipt_id == result.receipt_id and saved.lesson_reviews == result.lesson_reviews
    )
    assert restored.read().view.records[published.memory_id] == published


@pytest.mark.parametrize(
    "problem,reason",
    [
        ("old", "REVISION_CONFLICT"),
        ("wrong-id", "REVISION_CONFLICT"),
        ("invented", "INVALID_REQUEST"),
        ("symbol", "SOURCE_UNVERIFIED"),
        ("missing", "SOURCE_UNVERIFIED"),
        ("gap", "SOURCE_UNVERIFIED"),
        ("unrelated", "SOURCE_UNVERIFIED"),
        ("private", "SECRET_DETECTED"),
    ],
)
def test_reject_report_without_matching_active_plan_and_test(
    service, published, problem, reason
):
    item = review(published, observed())
    source = published.sources[1].model_copy(update={"source_id": "run"})
    if problem == "old":
        item["record_version"] = "0" * 64
    if problem == "wrong-id":
        item["memory_id"] = "mem-unknown"
    if problem == "invented":
        item["results"] = [observed(check_id="bogus")]
    if problem == "symbol":
        source = source.model_copy(update={"symbol": "other"})
    if problem == "missing":
        item["results"] = [observed(evidence_id="no")]
    if problem == "gap":
        item["results"] = [observed(check_id="restart")]
    if problem == "unrelated":
        source = published.sources[0].model_copy(
            update={"source_id": "run", "kind": "test", "symbol": "test_retry"}
        )
    if problem == "private":
        item["results"] = [observed(note="password=placeholder")]
    head = service.store.head()
    with pytest.raises(CairnError, match=reason):
        service.capture(
            closure(service, published, lesson_reviews=[item], test_evidence=[source])
        )
    assert service.store.head() == head


def test_report_ids_are_unambiguous_and_cannot_be_attached_to_a_rule(service, published):
    with pytest.raises(ValidationError):
        closure(service, published, lesson_reviews=[review(published)] * 2)
    with pytest.raises(ValidationError):
        closure(service, published, test_evidence=[published.sources[1]] * 2)
    mid = approve(service, service.capture(create(service, "policy")))
    rule = service.read().view.records[mid]
    with pytest.raises(CairnError, match="INVALID_REQUEST"):
        service.capture(closure(service, published, lesson_reviews=[review(rule)]))


def test_only_current_in_scope_complete_plans_and_real_pagination(
    service, lesson, repo, adapter
):
    rule = approve(service, service.capture(create(service, "policy")))
    pending = service.capture(create(service, "propose", publish_to="main", **lesson))
    q = QueryService(service)
    task = ContextRequest(
        task="retry", phase="review", scope={"modules": ["import"]}, token_budget=32000
    )
    assert not q.context(task).lessons
    mid = approve(service, pending)
    state = service.status()
    service.rebase(state["memory_revision"], state["code_snapshot"]["head_commit"])
    sync(service)
    full = q.context(task)
    (found,) = full.lessons
    assert found["memory_id"] == mid and found["diagnosis"] == lesson["diagnosis"]
    assert found["exceptions"] == ["empty request"]
    assert not q.context(
        ContextRequest(task="retry", phase="plan", scope={"modules": ["other"]})
    ).lessons
    limited = q.context(task.model_copy(update={"token_budget": 2900}))
    assert limited.mandatory_constraints[0]["memory_id"] == rule
    assert not limited.lessons and not any(
        d.get("memory_id") == mid for d in limited.supporting_documents
    )
    assert limited.coverage.lesson_checks_omitted == 2 and not limited.coverage.complete
    assert len(canonical(limited)) == limited.budget.used <= 2900
    assert q.query(MemoryQuery(scope=task.scope, kinds=["LESSON"], limit=1))["items"] == [found]
    before = service.read().view.records[mid]
    (repo / "import.py").write_text("def retry(key): return None\n")
    git(repo, "commit", "-qam", "Changed cause")
    stale = q.context(task)
    assert not stale.lessons and stale.stale_references[0]["source_id"] == "impl"
    assert q.get(GetRequest(memory_id=mid))["source_status"] == "NEEDS_REVIEW"
    req = closure(service, before, lesson_reviews=[review(before)], test_evidence=[])
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        service.capture(req)


def test_review_uses_pre_edit_version_even_if_same_transaction_updates_plan(
    service, lesson, published
):
    del lesson["kind"]
    lesson["diagnosis"]["verification"]["checks"][0]["check_id"] = "after"
    op = modify(service, published, "amend", **lesson).operations[0]
    req = request(service, "amend", operations=[op], lesson_reviews=[review(published)])
    receipt = service.capture(req)
    assert [r.status for r in receipt.lesson_reviews[0].results] == ["NOT_RUN", "NOT_RUN"]
    assert receipt.lesson_reviews[0].record_version == published.record_version
    new = service.read().view.records[published.memory_id]
    assert new.record_version != published.record_version
    assert service.capture(req) == receipt
    with pytest.raises(CairnError, match="REVISION_CONFLICT"):
        service.capture(closure(service, published))


def test_mcp_report_and_missing_evidence_are_snapshot_specific(service, published, tmp_path):
    params = server(tmp_path / "cfg")

    async def workflow():
        async with Client(params, read_timeout_seconds=15) as coding:
            tools = {t.name: t.input_schema for t in (await coding.list_tools()).tools}
            assert "lesson_reviews" in tools["change_capture"]["properties"]
            assert "verification" in json.dumps(tools["change_capture"])
            ctx = await invoke(
                coding,
                "context_get",
                dict(task="retry", phase="implement", scope=dict(modules=["import"])),
            )
            (lesson,) = ctx["lessons"]
            plan = lesson["diagnosis"]["verification"]
            assert plan["checks"][1]["gap"] and not ctx["mandatory_constraints"]
            result = observed(status="FAILED", note="Fixture failure")
            blocked = dict(
                check_id="restart", status="BLOCKED", note="No isolated restart facility"
            )
            req = closure(
                service, published, lesson_reviews=[review(published, blocked, result)]
            )
            saved = await invoke(coding, "change_capture", req.model_dump(mode="json"))
            assert saved["test_validation"] == "client_reported"
            assert saved["lesson_reviews"][0]["results"] == [result, blocked]
        async with Client(params, read_timeout_seconds=15) as next_session:
            assert (
                await invoke(next_session, "change_get", {"idempotency_key": "closure"})
                == saved
            )
            pack = await invoke(
                next_session,
                "context_get",
                dict(task="retry", phase="review", scope=dict(modules=["import"])),
            )
            assert pack["lessons"] == [lesson]
            assert "Fixture failure" not in json.dumps(pack)

    asyncio.run(workflow())
