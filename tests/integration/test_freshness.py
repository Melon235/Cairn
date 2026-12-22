"""Current advice and explicit source review must never be confused."""

import pytest

from cairn.context import ContextRequest, GetRequest, MemoryQuery, QueryService
from cairn.errors import CairnError
from cairn.git import git
from cairn.safety import canonical
from cairn.wiki import Wiki

from .support import approve, create, modify


def test_stale_optional_records_leave_advice_navigation_and_pagination(
    service, repo, monkeypatch
):
    monkeypatch.setenv("CAIRN_WIKI", "1")
    ids = set()
    for kind in ("LESSON", "ARCHITECTURE_DECISION", "DOMAIN_CONCEPT"):
        result = service.capture(
            create(
                service, kind, kind=kind, conditions=["When retrying"], body="Old suggestion"
            )
        )
        ids.add(result.accepted_ids[0] if result.accepted_ids else approve(service, result))
    rule = approve(service, service.capture(create(service, "rule")))
    read = QueryService(service)
    before = read.query(MemoryQuery(limit=1))
    assert before["total_count"] == 4
    (repo / "design.md").write_text("Revised retry requirements.\n")
    git(repo, "commit", "-qam", "new source")
    assert Wiki(service).build()["records"] == 0
    task = ContextRequest(task="retry", phase="plan", token_budget=24000)
    pack = read.context(task)
    assert {s["memory_id"] for s in pack.stale_references} == ids | {rule}
    assert not (pack.lessons or pack.decisions or pack.concepts or pack.navigation)
    assert "Old suggestion" not in pack.model_dump_json()
    assert [r["memory_id"] for r in pack.mandatory_constraints] == [rule]
    assert pack.mandatory_constraints[0]["source_status"] == "NEEDS_REVIEW"
    assert pack.budget.used == len(canonical(pack))
    with pytest.raises(CairnError, match="CURSOR_EXPIRED"):
        read.query(MemoryQuery(limit=1, cursor=before["next_cursor"]))
    assert read.query(MemoryQuery())["total_count"] == 1
    assert read.query(MemoryQuery(kinds=["LESSON"]))["total_count"] == 0
    tiny = read.context(task.model_copy(update={"token_budget": 100}))
    assert tiny.error_code == "MANDATORY_CONTEXT_OVERFLOW"
    assert (
        read.query(MemoryQuery.model_validate(tiny.coverage.mandatory_query))["items"]
        == pack.mandatory_constraints
    )
    for mid in ids:
        old = read.get(GetRequest(memory_id=mid))
        assert old["record"]["body"] == "Old suggestion"
        assert old["source_status"] == "NEEDS_REVIEW"
        assert old["stale_references"] == [
            dict(memory_id=mid, source_id="src", reason="SOURCE_MOVED_OR_CHANGED")
        ]
        with pytest.raises(CairnError, match="REVISION_CONFLICT"):
            read.get(GetRequest(memory_id=mid, record_version="0" * 64))


def test_reviewed_revision_returns_without_reintroducing_old_text(service, repo):
    mid = service.capture(create(service, kind="LESSON", conditions=["Timeout"])).accepted_ids[
        0
    ]
    (repo / "design.md").write_text("Poll before retry.\n")
    git(repo, "commit", "-qam", "new source")
    reader = QueryService(service)
    req = ContextRequest(task="retry", phase="plan")
    assert not reader.context(req).lessons
    original = service.read().view.records[mid]
    service.capture(
        modify(service, original, "fix", body="Poll before retry.", conditions=["Timeout"])
    )
    updated = reader.context(req)
    assert not updated.stale_references
    assert len(updated.lessons) == 1 and updated.lessons[0]["body"] == "Poll before retry."
    assert updated.lessons[0]["record_version"] != original.record_version
    assert reader.query(MemoryQuery(kinds=["LESSON"]))["items"] == updated.lessons
