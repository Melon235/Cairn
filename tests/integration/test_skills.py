"""Exercise typed host events, plus independent real SDK workflow cases."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

from mcp import Client

from cairn.archives import Archives
from cairn.server import TOOLS
from examples.skill_events import policies, route
from examples.verify_closure import verify

from .support import approve, create, request
from .test_mcp import invoke, server


def test_typed_event_routing_and_tool_manifest():
    cases = json.loads((Path(__file__).parents[2] / "evaluation/skills_cases.json").read_text())
    rules = list(policies())
    assert {r["skill"] for r in rules} == {
        "project-memory-" + s for s in ("context", "update", "archive")
    }
    for rule in rules:
        assert set(rule["tools"]) <= TOOLS.keys()
    results = []
    for origin, event, bound, expected in cases:
        selected = route(origin, event, bound)
        results.append((expected, selected))
        assert selected == ("project-memory-" + expected if expected else None)
    print(
        "Host event fixtures",
        json.dumps(
            dict(
                positive=sum(bool(expected) for expected, _ in results),
                negative=sum(not expected for expected, _ in results),
                wrong=sum(
                    (("project-memory-" + expected if expected else None) != chosen)
                    for expected, chosen in results
                ),
            )
        ),
    )


def test_event_to_sdk_read_then_write_and_receipt(service, tmp_path):
    rule = approve(service, service.capture(create(service)))
    params = server(tmp_path / "cfg")

    async def run():
        async with Client(params, read_timeout_seconds=15) as client:
            assert route("host", "scope_change", True) == "project-memory-context"
            status = await invoke(client, "project_status")
            pack = await invoke(
                client,
                "context_get",
                dict(task="retry", phase="implement", code_snapshot=status["code_snapshot"]),
            )
            assert pack["mandatory_constraints"][0]["memory_id"] == rule
            assert pack["coverage"]["complete"]
            assert route("host", "feature_done", True) == "project-memory-update"
            change = create(service, "implement", kind="IMPLEMENTATION_FACT")
            submitted = await invoke(client, "change_capture", change.model_dump(mode="json"))
            assert submitted["knowledge_effect"] == "UPDATED"
            noop = request(service, "format", noop_reason="Only moved whitespace")
            result = await invoke(client, "change_capture", noop.model_dump(mode="json"))
            assert result["knowledge_effect"] == "NO_KNOWLEDGE_CHANGE"
        for req, original in [(change, submitted), (noop, result)]:
            confirmed = await verify(params, req, code_complete=True)
            assert (
                confirmed["memory"] == "COMMITTED"
                and confirmed["receipt_id"] == original["receipt_id"]
            )
        mismatch = await verify(
            params, noop.model_copy(update={"summary": "different change"}), code_complete=True
        )
        assert mismatch == {"code": "COMPLETE", "memory": "MEMORY_CLOSURE_BLOCKED"}

    asyncio.run(run())


def test_real_service_unavailable_and_unconfirmed_write(service, tmp_path):
    req = request(service, "attempt", noop_reason="No change")
    params = server(tmp_path / "cfg")
    params.env["CAIRN_DSN"] = ""

    async def run():
        async with Client(params, read_timeout_seconds=10) as client:
            await invoke(
                client, "context_get", dict(task="review", phase="review"), "MEMORY_NOT_READY"
            )
            await invoke(
                client, "change_capture", req.model_dump(mode="json"), "MEMORY_NOT_READY"
            )
        failed = {"code": "COMPLETE", "memory": "MEMORY_CLOSURE_BLOCKED"}
        assert await verify(params, req, code_complete=True) == failed
        # The command itself cannot be launched in this second case.
        params.command = str(tmp_path / "no-such-cairn")
        assert await verify(params, req, code_complete=True) == failed
        assert await verify(params, req, code_complete=False) == {
            "code": "INCOMPLETE",
            "memory": "NOT_REQUESTED",
        }

    before = service.store.head()
    asyncio.run(run())
    assert service.store.head() == before


def test_archive_workflow_checks_verification_after_tick(service, tmp_path):
    params = server(tmp_path / "cfg")
    params.env["CAIRN_ALLOW_ARCHIVE_REQUEST"] = "1"

    async def run():
        async with Client(params, read_timeout_seconds=12) as client:
            assert route("user", "full_snapshot_requested", True) == "project-memory-archive"
            current = await invoke(client, "archive_status")
            args = dict(kind="full_snapshot", idempotency_key="release")
            queued = await invoke(client, "archive_request", args)
            assert queued["state"] == "REQUESTED" and not queued["verified"]
            assert await invoke(client, "archive_request", args) == queued
            Archives(service).create(due_only=True)
            status = await invoke(client, "archive_status", {"job_id": queued["job_id"]})
            published = status["job"]
            assert published["state"] == "PUBLISHED" and published["verified"]
            assert published["cutoff_memory_revision"] == current["committed_memory_revision"]

    asyncio.run(run())


def test_cli_closure_matches_key_change_and_whole_snapshot(service, repo, tmp_path):
    cmd = [
        sys.executable,
        "-m",
        "cairn.cli",
        "--config",
        str(tmp_path / "cfg"),
        "closure",
        "check",
    ]

    def check(change="fix", key="fix"):
        return subprocess.run([*cmd, "--key", key, "--change-id", change], capture_output=True)

    assert check().returncode == 1
    result = service.capture(create(service, "fix"))
    ok = check()
    assert ok.returncode == 0 and json.loads(ok.stdout)["receipt_id"] == result.receipt_id
    assert json.loads(ok.stdout)["knowledge_effect"] == "PROPOSED"
    assert json.loads(check("other").stderr)["error_code"] == "REVISION_CONFLICT"
    assert json.loads(check(key="other").stderr)["error_code"] == "NOT_FOUND"
    (repo / "new").write_text("work since the receipt")
    changed = check()
    assert (
        changed.returncode == 1
        and json.loads(changed.stderr)["error_code"] == "VERSION_UNRESOLVED"
    )
