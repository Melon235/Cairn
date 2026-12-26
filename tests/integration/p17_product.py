"""Installed client handoff using actual Cairn code, a new DB and test-only identities."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters

import cairn
from cairn.binding import load
from cairn.git import git
from cairn.service import MemoryService

from .support import approve

ROOT = Path(__file__).resolve().parents[2]
START = "b1dbf6bbd41644431f00d6e6fcd07987e3e9ddf6"
SOURCE = "docs/interface.md"
CLI = Path(sys.executable).with_name("cairn")


def checkout(repo):
    # All mutations are confined to a disposable copy. No inherited remote or shared objects.
    subprocess.run(
        ["git", "clone", "-q", "--no-hardlinks", "--no-checkout", "--", ROOT, repo],
        check=True,
    )
    git(repo, "remote", "remove", "origin")
    git(repo, "checkout", "-q", "--detach", START)


def cli(repo, cfg, *args, payload=None, error=None, discard=False):
    run = subprocess.run(
        [CLI, "--config", cfg, *args],
        input=json.dumps(payload).encode() if payload is not None else b"",
        cwd=repo,
        stdout=subprocess.DEVNULL if discard else subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
    )
    if error:
        assert run.returncode == 1 and json.loads(run.stderr)["error_code"] == error
    else:
        assert run.returncode == 0, run.stderr
    if not discard and not error:
        return json.loads(run.stdout)


def draft(state, key, body, kind):
    return dict(
        project_id="cairn",
        workspace_id="p17",
        change_id="id-" + key,
        idempotency_key=key,
        expected_memory_revision=state["committed_memory_revision"],
        code_snapshot=state["code_snapshot"],
        summary="Check receipt handling",
        operations=[
            dict(
                op="create",
                record=dict(
                    kind=kind,
                    title="Capture receipt",
                    body=body,
                    conditions=["After an interrupted capture"],
                    sources=[
                        dict(
                            source_id="guide",
                            kind="design_document",
                            repo="cairn",
                            path=SOURCE,
                            **state["source"],
                        )
                    ],
                ),
            )
        ],
    )


async def reconnect(cfg, first, rule, lesson, pending, stale):
    # New transport and process. No cached tool replies or transcript from the first client.
    params = StdioServerParameters(
        command=str(CLI),
        args=["--config", str(cfg), "serve"],
        env={"CAIRN_DSN": os.environ["CAIRN_DSN"]},
    )
    async with Client(params, read_timeout_seconds=20) as client:

        async def read(name, **args):
            reply = await client.call_tool(name, args)
            assert not reply.is_error
            return reply.structured_content

        receipt = await read("change_get", idempotency_key="recovery")
        assert receipt["receipt_id"] == first["receipt_id"]
        assert receipt["memory_revision"] == first["memory_revision"]
        assert (await read("change_get", idempotency_key="proposal"))["proposal_ids"] == pending
        context = await read("context_get", task="Capture receipt", phase="implement")
        (active,) = context["mandatory_constraints"]
        assert active["memory_id"] == rule and active["body"] == "Keep the original key."
        assert "Replace the key" not in str(context)
        detail = await read("memory_get", memory_id=lesson)
        assert detail["record"]["body"] == "Fetch the receipt before retry."
        if stale:
            assert context["lessons"] == []
            assert detail["source_status"] == active["source_status"] == "NEEDS_REVIEW"
            assert {s["memory_id"] for s in context["stale_references"]} == {rule, lesson}
        else:
            assert [item["memory_id"] for item in context["lessons"]] == [lesson]
            assert context["stale_references"] == []


def test_installed_capture_interruption_and_two_new_mcp_sessions(tmp_path):
    assert Path(cairn.__file__).is_relative_to(sys.prefix)
    repo, cfg = tmp_path / "repo", tmp_path / "binding"
    checkout(repo)
    cli(
        repo,
        cfg,
        "project",
        "bind",
        "--project",
        "cairn",
        "--workspace",
        "p17",
        "--home",
        tmp_path / "data",
    )
    cli(repo, cfg, "migrate")

    def state():
        status = cli(repo, cfg, "status")
        source = cli(repo, cfg, "source", SOURCE)
        status["source"] = {k: source[k] for k in ("code_commit", "content_sha256")}
        return status

    request = draft(state(), "recovery", "Fetch the receipt before retry.", "LESSON")
    # The first client discards *all* response bytes. Only the next process has a receipt.
    cli(repo, cfg, "capture", "-", payload=request, discard=True)
    first = cli(repo, cfg, "change-get", "recovery")
    (lesson,) = first["accepted_ids"]
    assert first["durability"] == "COMMITTED"
    assert cli(repo, cfg, "capture", "-", payload=request) == first
    cli(
        repo,
        cfg,
        "capture",
        "-",
        payload={**request, "summary": "Altered request"},
        error="IDEMPOTENCY_KEY_REUSED",
    )
    assert state()["committed_memory_revision"] == first["memory_revision"]
    assert cli(repo, cfg, "query", "-", payload={})["total_count"] == 1
    closure = ("closure", "check", "--key", "recovery", "--change-id", "id-recovery")
    assert cli(repo, cfg, *closure)["receipt_id"] == first["receipt_id"]

    # Seed the approved constraint in this disposable fixture only. Neither client can approve.
    service = MemoryService(load(cfg))
    initial = draft(state(), "initial", "Keep the original key.", "BUSINESS_RULE")
    cli(repo, cfg, "capture", "-", payload=initial)
    rule = approve(service, service.change_get("initial"))
    change = draft(state(), "proposal", "Replace the key.", "BUSINESS_RULE")
    change["operations"][0].update(
        op="revise",
        target_id=rule,
        expected_record_version=service.read().view.records[rule].record_version,
    )
    proposal = cli(repo, cfg, "capture", "-", payload=change)
    assert proposal["knowledge_effect"] == "PROPOSED" and proposal["proposal_ids"]
    session = (cfg, first, rule, lesson, proposal["proposal_ids"])
    asyncio.run(reconnect(*session, stale=False))

    (repo / SOURCE).write_text("Updated guide, awaiting source review.\n")
    git(repo, "commit", "-qam", "Update source in disposable copy")
    asyncio.run(reconnect(*session, stale=True))
    assert cli(repo, cfg, "change-get", "recovery")["receipt_id"] == first["receipt_id"]
    cli(repo, cfg, *closure, error="VERSION_UNRESOLVED")
    now = cli(repo, cfg, "context", "-", payload=dict(task="Capture receipt", phase="plan"))
    assert (
        not now["lessons"]
        and now["mandatory_constraints"][0]["source_status"] == "NEEDS_REVIEW"
    )
    assert cli(repo, cfg, "query", "-", payload={})["total_count"] == 1
    assert state()["committed_memory_revision"] == proposal["memory_revision"]
