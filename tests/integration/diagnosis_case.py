"""Opt-in real source, independent MCP readers and an isolated archive restore."""

import asyncio
import json
import os
import subprocess
from pathlib import Path

import pytest
from mcp import Client

from cairn import atlas
from cairn.archives import Archives
from cairn.binding import bind
from cairn.code import source_digest
from cairn.evidence import sync
from cairn.git import commit
from cairn.safety import digest
from cairn.service import MemoryService

from .test_mcp import invoke, server

FIX = "a9014ad60dab2267a9e95515fc2d6c84dcef4ee3"
KEY = "isolate-stale-advice"


@pytest.mark.parametrize("with_plan", [False, True], ids=["legacy", "verification"])
def test_real_stale_advice_lesson_and_archive(tmp_path, monkeypatch, with_plan):
    root = Path(__file__).resolve().parents[2]
    repo = tmp_path / "checkout"
    git = ["git", "-c", "core.hooksPath=/dev/null"]
    subprocess.run(
        [*git, "clone", "-q", "--no-hardlinks", "--no-checkout", root, repo], check=True
    )
    subprocess.run([*git, "-C", repo, "checkout", "-q", "--detach", FIX], check=True)
    assert commit(repo) == FIX
    cfg = tmp_path / "cfg"
    service = MemoryService(bind(cfg, tmp_path / "home", repo, "cairn", "fixes"))
    service.db.migrate()
    sources = [
        dict(
            repo="cairn",
            code_commit=FIX,
            path=name,
            source_id=kind,
            kind=kind,
            content_sha256=source_digest(repo, FIX, name),
        )
        for kind, name in (
            ("code", "src/cairn/context.py"),
            ("test", "tests/integration/test_freshness.py"),
        )
    ]
    detail = dict(
        symptom="A lesson with a changed source appeared as current advice.",
        cause="Structured optional groups iterated scope matches before filtering by source validity.",
        regression="Commit a source change and check that only a review warning remains for the lesson.",
        cause_source_id="code",
        test_source_id="test",
    )
    if with_plan:
        sources[1]["symbol"] = (
            "test_stale_optional_records_leave_advice_navigation_and_pagination"
        )
        detail["verification"] = dict(
            invariants=["Navigation and optional advice must share a source-checked view."],
            checks=[
                dict(
                    check_id="stale",
                    failure_mode="A withdrawn lesson leaks through navigation.",
                    exercise="Change the cited file, commit, then request the old scope.",
                    expected="The lesson and its navigation leave the current view.",
                    test_source_id="test",
                    runner="pytest",
                ),
                dict(
                    check_id="other-client",
                    failure_mode="A disconnected client may hold a previous version.",
                    exercise="Reconnect after a source edit.",
                    expected="Client requests fresh advice.",
                    gap="No third-party client fixture is registered.",
                ),
            ],
        )
    record = dict(
        kind="LESSON",
        title="Stale advice in a task context",
        body="Select optional records and navigation from the source-checked view.",
        conditions=["A previously accepted source changes at HEAD."],
        exceptions=["Keep mandatory constraints with their review warning."],
        scope=dict(paths=["src/cairn/context.py"]),
        sources=sources,
        diagnosis=detail,
    )
    page = dict(
        op="create",
        page_id="freshness",
        kind="lesson",
        title="Reviewing changed sources",
        scope=record["scope"],
        sections=[
            dict(
                section_id="check",
                title="Check",
                body="Look up stale IDs explicitly before revising the record.",
            )
        ],
        references=[dict(operation_index=0, source_ids=["code", "test"])],
    )

    async def write():
        async with Client(server(cfg), read_timeout_seconds=30) as writer:
            tools = {t.name: t for t in (await writer.list_tools()).tools}
            assert "diagnosis" in json.dumps(tools["change_capture"].input_schema)
            status = await invoke(writer, "project_status")
            req = dict(
                project_id="cairn",
                workspace_id="fixes",
                change_id=KEY,
                idempotency_key=KEY,
                expected_memory_revision=status["memory_revision"],
                code_snapshot=status["code_snapshot"],
                summary="Explain the source validity filter",
                test_evidence=[sources[1]],
                operations=[dict(op="create", record=record)],
                wiki_changes=[page],
            )
            receipt = await invoke(writer, "change_capture", req)
            assert receipt["test_validation"] == "client_reported"
            assert await invoke(writer, "change_capture", req) == receipt
            return receipt

    receipt = asyncio.run(write())
    (mid,) = receipt["accepted_ids"]

    async def read(config, *, semantic=False):
        params = server(config)
        if semantic:
            params.env.update(
                {
                    k: os.environ[k]
                    for k in (*atlas.VARIABLES, "HF_HOME", "CUDA_VISIBLE_DEVICES")
                    if k in os.environ
                }
            )
        async with Client(params, read_timeout_seconds=220 if semantic else 30) as reader:
            saved = await invoke(reader, "change_get", dict(idempotency_key=KEY))
            assert saved["receipt_id"] == receipt["receipt_id"]
            pack = await invoke(
                reader,
                "context_get",
                dict(
                    task="Review stale lesson",
                    phase="review",
                    scope=record["scope"],
                    token_budget=20000,
                ),
            )
            (lesson,) = pack["lessons"]
            assert (
                lesson["diagnosis"] == detail and lesson["exceptions"] == record["exceptions"]
            )
            assert lesson["memory_id"] == mid and lesson["validation_state"] == "source_checked"
            readback = await invoke(
                reader,
                "memory_get",
                dict(memory_id=mid, record_version=lesson["record_version"]),
            )
            assert readback["record"] == lesson
            if with_plan:
                if config == cfg:
                    review = dict(
                        project_id="cairn",
                        workspace_id="fixes",
                        change_id="read-review",
                        idempotency_key="read-review",
                        expected_memory_revision=pack["memory_revision"],
                        code_snapshot=pack["code_snapshot"],
                        summary="Review the available evidence",
                        noop_reason="Roundtrip only, no code change",
                        lesson_reviews=[
                            dict(
                                memory_id=mid,
                                record_version=lesson["record_version"],
                                results=[
                                    dict(
                                        check_id="other-client",
                                        status="BLOCKED",
                                        note="No external client in this run.",
                                    )
                                ],
                            )
                        ],
                    )
                    await invoke(reader, "change_capture", review)
                report = await invoke(reader, "change_get", dict(idempotency_key="read-review"))
                (observation,) = report["lesson_reviews"]
                assert observation["record_version"] == lesson["record_version"]
                assert [r["status"] for r in observation["results"]] == ["NOT_RUN", "BLOCKED"]
                assert report["test_validation"] == "client_reported"
            wiki = await invoke(reader, "wiki_get", dict(page_id="freshness"))
            assert wiki["page"]["sections"] == page["sections"]
            assert wiki["page"]["references"][0]["record_version"] == lesson["record_version"]
            if semantic:
                assert wiki["index_status"] == "READY"
                assert pack["retrieval_mode"] == "STRUCTURED+HYBRID"
                assert pack["coverage"]["complete"] and not pack["degradation_reasons"]
                assert pack["wiki_context"][0]["body"] == page["sections"][0]["body"]
                docs = pack["supporting_documents"]
                assert all(d["ordering"] == "RERANKER" for d in docs)
                assert not pack.get("rerank_trace")
                if with_plan:
                    assert any(
                        d.get("memory_id") == mid and "withdrawn lesson leaks" in d["content"]
                        for d in pack["supporting_documents"]
                    )
                assert any(
                    d.get("memory_id") == mid
                    and all(
                        detail[k] in d["content"] for k in ("symptom", "cause", "regression")
                    )
                    for d in docs
                )
                print(
                    json.dumps(
                        dict(
                            mode=pack["retrieval_mode"],
                            parents=len(docs),
                            trace_id=pack["trace_id"],
                            index=wiki["index_status"],
                        )
                    )
                )
            return lesson, wiki["page"]

    lesson, published = asyncio.run(read(cfg))
    arch = Archives(service)
    aid = arch.create("manual")["archive_id"]
    assert arch.verify(aid)["status"] == "VERIFIED"
    target = tmp_path / "restored"
    report = arch.restore(aid, target)
    assert report["status"] == "RESTORED" and report["semantic_index"] == "REBUILD_REQUIRED"
    destination = os.getenv("CAIRN_TEST_RESTORE_DSN")
    if destination:
        monkeypatch.setenv("CAIRN_DSN", destination)
    fresh_config = tmp_path / "fresh"
    fresh = MemoryService(bind(fresh_config, target, repo, "cairn", "fixes"))
    if destination:
        with service.db.connection() as a, fresh.db.connection() as b:
            assert a.info.dbname != b.info.dbname
        fresh.db.migrate()
        assert fresh.repair() == service.store.head()
    assert asyncio.run(read(fresh_config)) == (lesson, published)
    semantic = os.getenv("CAIRN_TEST_LESSON_ATLAS") == "1"
    if semantic:
        assert atlas.configured() and not os.getenv("CAIRN_RERANK_ENV")
        built = sync(fresh)
        assert built["built_documents"] == 2 and built["reused_documents"] == 0
        assert asyncio.run(read(fresh_config, semantic=True)) == (lesson, published)
    print(
        json.dumps(
            dict(
                fix=FIX,
                verification=with_plan,
                receipt_id=receipt["receipt_id"],
                record_version=lesson["record_version"],
                diagnosis=digest(detail),
                page_version=published["page_version"],
                archive=aid,
                restored=report["status"],
                index=report["semantic_index"],
                independent_db=bool(destination),
                stdio_sessions=4 if semantic else 3,
            ),
            sort_keys=True,
        )
    )
