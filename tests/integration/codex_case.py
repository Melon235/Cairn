"""A real Codex tool workflow and exact restoration. No model turn or remote call."""

import json
import os

from cairn.binding import bind
from cairn.git import git
from cairn.pages import WikiGet
from cairn.safety import canonical, digest
from cairn.service import MemoryService
from examples.skill_events import route
from scripts.codex_session import codex_tools, install_fixture_skills

from .support import draft
from .test_archive import _cli
from .test_pages import op_ref, page, record_ref


def closure(call, key, **payload):
    status = call("project_status")
    request = dict(
        project_id=status["project_id"],
        workspace_id=status["workspace_id"],
        expected_memory_revision=status["committed_memory_revision"],
        code_snapshot=status["code_snapshot"],
        change_id=key,
        idempotency_key=key,
        summary=key,
        **payload,
    )
    saved = call("change_capture", request)
    recovered = call("change_get", {"idempotency_key": key})
    assert saved == recovered and saved["durability"] == "COMMITTED"
    assert saved["projection_status"] == "READY" and saved["index_status"] == "PENDING"
    return saved


def test_codex_incremental_workflow_and_empty_root_restoration(
    service, repo, tmp_path, monkeypatch
):
    install_fixture_skills(repo)
    git(repo, "add", ".agents/skills")
    git(repo, "commit", "-qm", "Install test project workflows")
    config = tmp_path / "cfg"
    # Control-plane scheduling is separate from the skill and user installation.
    monkeypatch.setenv("CAIRN_ARCHIVE_CLOSURES", "3")
    assert _cli(config, "maintenance", "tick", "--due-only")["state"] == "NOT_DUE"
    audits = []
    with codex_tools(repo, config) as (call, audit):
        assert route("host", "plan_feature", True) == "project-memory-context"
        initial = call("project_status")
        assert initial["code_snapshot"] == service.status()["code_snapshot"] | {
            "captured_at": initial["code_snapshot"]["captured_at"]
        }
        before = call(
            "context_get",
            dict(task="Implement retry", phase="plan", code_snapshot=initial["code_snapshot"]),
        )
        assert not before["mandatory_constraints"]
        proposed = closure(
            call, "contract", operations=[dict(op="create", record=draft(service))]
        )
        assert proposed["proposal_ids"] and not proposed["accepted_ids"]
        pid = proposed["proposal_ids"][0]
        shown = _cli(config, "proposal", "show", pid)
        # Simulated operator approval in the test-only project, outside MCP.
        approved = _cli(
            config,
            "proposal",
            "approve",
            pid,
            "--digest",
            shown["proposal_digest"],
            "--expected-revision",
            proposed["memory_revision"],
        )
        rule = service.read().view.records[approved["memory_id"]]
        assert route("host", "feature_done", True) == "project-memory-update"
        overview = dict(
            page(
                record_ref(rule), page_id="overview", body="Preserve batch identity on retry."
            ),
            kind="overview",
            title="Batch import",
            scope={},
        )
        overview["sections"] = overview["sections"][:1]
        workflow = page(record_ref(rule), page_id="binding")
        first = closure(call, "start", wiki_changes=[overview, workflow])
        old = call("wiki_get", {"page_id": "binding"})["page"]
        unchanged = call("wiki_get", {"page_id": "overview"})["page"]
        assert old["page_version"] == first["wiki_results"][1]["page_version"]
        audits.append(audit)
    with codex_tools(repo, config) as (call, audit):
        state = call("project_status")
        assert state["memory_revision"] == first["memory_revision"]
        assert state["wiki"]["total"] == 2 and not state["wiki"]["needs_review"]
        pack = call(
            "context_get",
            dict(
                task="Check retry attempts",
                phase="implement",
                scope={"modules": ["ingestion"]},
                code_snapshot=state["code_snapshot"],
            ),
        )
        assert pack["mandatory_constraints"][0]["memory_id"] == rule.memory_id
        assert call("wiki_get", {"page_id": "binding"})["page"] == old
        assert (
            call(
                "memory_get",
                {"memory_id": rule.memory_id, "record_version": rule.record_version},
            )["record"]["body"]
            == rule.body
        )
        # A local edit sends the entire page under the latest whole-page CAS.
        changed = page(
            record_ref(rule), op_ref(), page_id="binding", version=old["page_version"]
        )
        changed["sections"][1]["body"] = (
            "Each attempt reuses the original batch ID.\n\n请保留原始标识。"
        )
        lesson = draft(
            service,
            kind="LESSON",
            body="Verify retry identity against the import contract.",
            conditions=["When retrying a batch"],
        )
        second = closure(
            call,
            "attempts",
            operations=[dict(op="create", record=lesson)],
            wiki_changes=[changed],
        )
        assert (
            second["accepted_ids"]
            and second["wiki_results"][0]["publication_status"] == "PUBLISHED"
        )
        assert call("wiki_get", {"page_id": "overview"})["page"] == unchanged
        updated = call("wiki_get", {"page_id": "binding"})["page"]
        assert updated["sections"][0] == old["sections"][0]
        assert updated["sections"][1] == changed["sections"][1]
        assert updated["page_version"] != old["page_version"]
        audits.append(audit)
    with codex_tools(repo, config) as (call, audit):
        assert call("change_get", dict(idempotency_key="attempts")) == second
        assert (
            call(
                "wiki_get",
                dict(
                    page_id="binding",
                    section_id="attempt",
                    page_version=updated["page_version"],
                ),
            )["page"]["sections"]
            == updated["sections"][1:]
        )
        no_op = closure(
            call,
            "format",
            noop_reason="Only presentation changed. The import contract is unchanged.",
        )
        assert no_op["knowledge_effect"] == "NO_KNOWLEDGE_CHANGE"
        assert route("service", "archive_due", True) == "project-memory-archive"
        status = call("archive_status")
        assert status["archive_due"] and "CLOSURES" in status["due_reasons"]
        args = dict(kind="full_snapshot", idempotency_key="milestone")
        job = call("archive_request", args)
        assert (
            job["state"] == "REQUESTED"
            and not job["verified"]
            and job == call("archive_request", args)
        )
        cutoff = no_op["memory_revision"]
        assert job["cutoff_memory_revision"] == cutoff
        # A post-cutoff write must not be folded into this job.
        later = page(
            record_ref(rule),
            page_id="binding",
            version=updated["page_version"],
            body="After cutoff",
        )
        closure(call, "after", wiki_changes=[later])
        tick = _cli(config, "maintenance", "tick", "--due-only")
        current = call("archive_status", dict(job_id=job["job_id"]))["job"]
        assert (
            current["state"] == "PUBLISHED"
            and current["verified"]
            and tick["archive_id"] == current["archive_id"]
        )
        aid = current["archive_id"]
        audits.append(audit)

    verified = _cli(config, "archive", "verify", aid)
    target = tmp_path / "empty"
    target.mkdir()
    restored = _cli(config, "archive", "restore", aid, "--target", target)
    assert (
        restored["status"] == "RESTORED" and restored["activation"] == "EXPLICIT_BIND_REQUIRED"
    )
    assert restored["wiki_pages"] == verified["wiki_pages"] == 2
    assert restored["cutoff_memory_revision"] == verified["cutoff_memory_revision"] == cutoff
    assert restored["semantic_index"] == "REBUILD_REQUIRED" and verified["status"] == "VERIFIED"
    # Restore verification is registered atomically in the archive control DB.
    # Optionally activate the isolated root against a second test-only DB.
    destination = os.getenv("CAIRN_TEST_RESTORE_DSN")
    if destination:
        monkeypatch.setenv("CAIRN_DSN", destination)
    restored_config = tmp_path / "restored-config"
    fresh = MemoryService(bind(restored_config, target, repo, "shop", "dev"))
    if destination:
        with service.db.connection() as source, fresh.db.connection() as new:
            assert source.info.dbname != new.info.dbname
        assert _cli(restored_config, "migrate") == {"schema_version": 4}
        assert fresh.status()["projected_memory_revision"] is None
        assert fresh.repair() == cutoff
        assert fresh.status()["projected_memory_revision"] == cutoff
    assert fresh.store.head() == cutoff and fresh.store.read(cutoff) == service.store.read(
        cutoff
    )
    assert fresh.store.read(first["memory_revision"]) == service.store.read(
        first["memory_revision"]
    )
    assert service.wiki_get(WikiGet(page_id="binding"))["page"] != updated
    # The immutable receipt at cutoff is identical. Scheduling belongs to the
    # active root and catalog, and is recomputed on every change_get.
    published_receipt = service.change_get("attempts").model_dump(mode="json")
    assert published_receipt["archive_due"] is False
    with codex_tools(repo, restored_config) as (call, audit):
        status = call("project_status")
        assert status["indexed_memory_revision"] is None and status["memory_revision"] == cutoff
        recovered = call("change_get", dict(idempotency_key="attempts"))
        assert recovered == second
        assert recovered["archive_due"] is status["archive_due"] is True
        assert recovered == {**published_receipt, "archive_due": True}
        call("change_get", dict(idempotency_key="after"), error="NOT_FOUND")
        for expected in [unchanged, updated]:
            read = call("wiki_get", {"page_id": expected["page_id"]})
            assert read["current"] and read["index_status"] == "NOT_INDEXED"
            assert canonical(read["page"]) == canonical(expected)
            assert _cli(restored_config, "wiki", "get", expected["page_id"]) == read
        assert (
            call(
                "memory_get", dict(memory_id=rule.memory_id, record_version=rule.record_version)
            )["record"]["body"]
            == rule.body
        )
        audits.append(audit)
    print(
        json.dumps(
            dict(
                host_sessions=audits,
                separate_projection_db=bool(destination),
                archive_id=aid,
                cutoff=cutoff,
                restored=restored["status"],
                snapshot=restored["snapshot_sha256"],
                receipt_id=second["receipt_id"],
                index=restored["semantic_index"],
                wiki=[
                    dict(
                        id=p["page_id"],
                        version=p["page_version"],
                        sections=digest(p["sections"]),
                        references=digest(p["references"]),
                    )
                    for p in [unchanged, updated]
                ],
            )
        )
    )
