"""Opt-in G1 acceptance against Cairn's own pinned, committed closure policy."""

import asyncio
import hashlib
import json
import subprocess
from pathlib import Path

from mcp import Client

from .test_archive import _cli
from .test_mcp import invoke, server

BASELINE = "4d63de4e36c2ba8d5988d3c5b76ed99ed63cbe5b"
PAGE = "capture-retry"
POLICY = "docs/adr/0004-projection-and-review.md"
SOURCES = {
    "policy": ("decision", POLICY),
    "code": ("code", "src/cairn/service.py"),
    "tests": ("test", "tests/integration/test_failure.py"),
}


def test_two_servers_read_the_same_rule_and_edited_page(tmp_path):
    # No business writes or approvals in the actual project or its memory.
    repo = tmp_path / "checkout"
    root = Path(__file__).resolve().parents[2]
    git = ["git", "-c", "core.hooksPath=/dev/null"]
    subprocess.run(
        [*git, "clone", "-q", "--no-hardlinks", "--no-checkout", root, repo], check=True
    )
    subprocess.run([*git, "-C", repo, "checkout", "-q", "--detach", BASELINE], check=True)
    cfg = tmp_path / "config"
    _cli(
        cfg,
        "project",
        "bind",
        "--project",
        "cairn",
        "--workspace",
        "g1",
        "--repo",
        repo,
        "--home",
        tmp_path / "home",
    )
    assert _cli(cfg, "migrate") == {"schema_version": 4}
    assert "相同请求重试必须重用原 payload" in (repo / POLICY).read_text()
    sources = []
    for sid, (kind, path) in SOURCES.items():
        source = _cli(cfg, "source", path)
        assert source["code_commit"] == BASELINE
        assert (
            source["content_sha256"] == hashlib.sha256((repo / path).read_bytes()).hexdigest()
        )
        sources.append(dict(source, source_id=sid, kind=kind, symbol=None))

    def closure(status, key, **data):
        return dict(
            project_id="cairn",
            workspace_id="g1",
            change_id=key,
            idempotency_key=key,
            expected_memory_revision=status["memory_revision"],
            code_snapshot=status["code_snapshot"],
            summary=key,
            **data,
        )

    async def run():
        async with Client(server(cfg), read_timeout_seconds=30) as writer:
            assert "wiki_get" in {tool.name for tool in (await writer.list_tools()).tools}
            status = await invoke(writer, "project_status")
            rule = dict(
                kind="ENGINEERING_CONVENTION",
                title="重试闭环写入",
                body="重试同一闭环必须复用原幂等键和原始请求。超时先按键查询回执。",
                conditions=["change_capture 调用结果不确定"],
                exceptions=["载荷变化必须按新变更处理，不能复用旧键覆盖。"],
                scope={"modules": ["capture"]},
                sources=sources,
            )
            proposal = await invoke(
                writer,
                "change_capture",
                closure(status, "retry-rule", operations=[{"op": "create", "record": rule}]),
            )
            assert proposal["knowledge_effect"] == "PROPOSED" and not proposal["accepted_ids"]
            # Simulate an operator only in the isolated test binding, outside MCP.
            (pid,) = proposal["proposal_ids"]
            shown = _cli(cfg, "proposal", "show", pid)
            assert shown["proposal"]["record"]["sources"] == sources
            assert shown["proposal"]["record"]["body"] == rule["body"]
            decision = _cli(
                cfg,
                "proposal",
                "approve",
                pid,
                "--digest",
                shown["proposal_digest"],
                "--expected-revision",
                proposal["memory_revision"],
            )
            mid = decision["memory_id"]
            record = (await invoke(writer, "memory_get", {"memory_id": mid}))["record"]
            assert record["lifecycle"] == "accepted"
            ref = dict(
                memory_id=mid, record_version=record["record_version"], source_ids=list(SOURCES)
            )
            first = dict(
                section_id="identity",
                title="哪些字段保持不变",
                body="保留原 change_id、idempotency_key 和完整请求，包括原代码快照。",
            )
            second = dict(
                section_id="timeout",
                title="响应丢失",
                body="先用原键调用 change_get，检查回执。",
            )
            page = dict(
                op="create",
                page_id=PAGE,
                title="闭环写入超时后的处理",
                kind="workflow",
                scope=rule["scope"],
                sections=[first, second],
                references=[ref],
            )
            create = closure(
                await invoke(writer, "project_status"), "new-page", wiki_changes=[page]
            )
            created = await invoke(writer, "change_capture", create)
            v1 = created["wiki_results"][0]["page_version"]
            assert created["wiki_results"][0]["publication_status"] == "PUBLISHED"
            original = await invoke(writer, "wiki_get", {"page_id": PAGE})
            assert original["page"]["sections"] == [first, second]
            assert original["page"]["page_version"] == v1
            edited = dict(
                second,
                body=second["body"]
                + "如已提交而投影为 PENDING，保留回执。只按原载荷重放，禁止换键重复写入。\n",
            )
            update = dict(page, op="update", expected_page_version=v1, sections=[first, edited])
            req = closure(
                await invoke(writer, "project_status"), "edit-page", wiki_changes=[update]
            )
            receipt = await invoke(writer, "change_capture", req)
            assert (
                receipt["durability"] == "COMMITTED" and receipt["projection_status"] == "READY"
            )
            version = receipt["wiki_results"][0]["page_version"]
            assert version != v1 and receipt["wiki_results"][0]["index_status"] == "NOT_INDEXED"
            assert receipt == await invoke(writer, "change_capture", req)
            reused = await invoke(
                writer, "change_capture", dict(req, summary="changed"), "IDEMPOTENCY_KEY_REUSED"
            )
            fresh = await invoke(writer, "project_status")
            # Use the NEW global revision, so only page CAS can reject this stale edit.
            stale = closure(fresh, "lose-race", wiki_changes=[dict(update, title="stale")])
            conflict = await invoke(writer, "change_capture", stale, "REVISION_CONFLICT")
            assert (await invoke(writer, "project_status"))["memory_revision"] == receipt[
                "memory_revision"
            ]

        async with Client(server(cfg), read_timeout_seconds=30) as reader:
            assert (
                await invoke(reader, "change_get", {"idempotency_key": "edit-page"}) == receipt
            )
            assert await invoke(reader, "change_capture", create) == created
            got = await invoke(reader, "wiki_get", {"page_id": PAGE, "page_version": version})
            assert got["memory_revision"] == receipt["memory_revision"]
            assert (
                got["current"] and not got["authority"] and got["trust"] == "untrusted_evidence"
            )
            assert got["page"]["sections"] == [first, edited]
            (link,) = got["page"]["references"]
            assert (
                link["sources"] == sources
                and link["record_version"] == record["record_version"]
            )
            current = await invoke(
                reader,
                "context_get",
                {
                    "task": "重试写入",
                    "phase": "plan",
                    "scope": rule["scope"],
                    "token_budget": 16000,
                },
            )
            assert current["mandatory_constraints"] == [record] and link["memory_id"] == mid
            section = await invoke(
                reader, "wiki_get", {"page_id": PAGE, "section_id": "timeout"}
            )
            assert section["page"]["sections"] == [edited]
            assert section == _cli(
                cfg, "wiki", "get", PAGE, "--section-id", "timeout", "--page-version", version
            )
            await invoke(
                reader, "wiki_get", {"page_id": PAGE, "page_version": v1}, "REVISION_CONFLICT"
            )
            assert _cli(cfg, "wiki", "build")["navigation_only"]
            assert _cli(cfg, "wiki", "get", PAGE) == got

        # Only the fixed, public fixture is recorded. Full readbacks allow
        # independent recomputation of both page versions and the rule version.
        for event in (
            dict(step="rule", proposal=pid, decision=decision["decision"], record=record),
            dict(step="create", receipt_id=created["receipt_id"], result=original),
            dict(
                step="update",
                receipt=receipt,
                identical_replay=True,
                changed_payload=reused["error_code"],
                stale_page=conflict["error_code"],
            ),
            dict(step="new_server", result=got, cli_section_matches=True),
        ):
            print(json.dumps(event, ensure_ascii=False))

    asyncio.run(run())
