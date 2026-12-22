import asyncio
import json
import os
import sys

import pytest
from mcp import Client, StdioServerParameters

from .support import create


def server(config):
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "cairn.cli", "--config", str(config), "serve", "--transport", "stdio"],
        env={"CAIRN_DSN": os.environ["CAIRN_DSN"]},
    )


async def invoke(client, name, args=None, error=None):
    reply = await client.call_tool(name, args or {})
    assert reply.is_error == bool(error), reply.content
    assert reply.structured_content == json.loads(reply.content[0].text)
    if error:
        assert reply.structured_content["error_code"] == error
        assert set(reply.structured_content) == {
            "error_code",
            "safe_message",
            "trace_id",
            "retryable",
        }
    return reply.structured_content


@pytest.mark.parametrize(
    ("mode", "version"), [("auto", "2026-07-28"), ("legacy", "2025-11-25")]
)
def test_stdio_roundtrip(service, tmp_path, mode, version):
    params = server(tmp_path / "cfg")

    async def run():
        async with Client(params, mode=mode, read_timeout_seconds=12) as client:
            assert client.protocol_version == version
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert set(tools) == {
                "project_status",
                "memory_get",
                "memory_query",
                "wiki_get",
                "context_get",
                "change_capture",
                "change_get",
                "archive_status",
                "archive_request",
            }
            assert tools["change_capture"].input_schema["additionalProperties"] is False
            status = await invoke(client, "project_status")
            assert status["project_id"] == "shop"
            before = await invoke(client, "context_get", dict(task="import", phase="plan"))
            assert not before["mandatory_constraints"]
            req = create(service, kind="IMPLEMENTATION_FACT").model_dump(mode="json")
            bad = {**req, "approved_by": "PRIVATE_SENTINEL"}
            denied = await invoke(client, "change_capture", bad, "INVALID_REQUEST")
            assert "PRIVATE_SENTINEL" not in str(denied)
            first = await invoke(client, "change_capture", req)
            assert first["projection_status"] == "READY"
            assert await invoke(client, "change_capture", req) == first
            await invoke(client, "project_status", {"repo": "/untrusted"}, "INVALID_REQUEST")
            await invoke(
                client,
                "archive_request",
                {"kind": "full_snapshot", "idempotency_key": "a"},
                "SCOPE_DENIED",
            )
            assert (await invoke(client, "archive_status"))["closures_since_archive"] == 1
        # A fresh process must retrieve the receipt and the actual record.
        async with Client(params, mode=mode, read_timeout_seconds=12) as client:
            current = await invoke(client, "change_get", {"idempotency_key": "c1"})
            assert current == first
            context = await invoke(
                client, "context_get", {"task": "retry", "phase": "implement"}
            )
            record = context["implementation_facts"][0]
            assert record["memory_id"] == first["accepted_ids"][0]
            assert (await invoke(client, "memory_query"))["items"] == [record]
            assert (await invoke(client, "memory_get", {"memory_id": record["memory_id"]}))[
                "record"
            ] == record
            await invoke(
                client,
                "memory_get",
                {"memory_id": record["memory_id"], "record_version": "0" * 64},
                "REVISION_CONFLICT",
            )

    asyncio.run(run())


def test_stdio_emits_only_protocol_messages_and_safe_errors(service, tmp_path):
    """Tap the actual server pipes. Use the SDK, without composing any wire requests."""
    wrapper = tmp_path / "relay.py"
    audit = tmp_path / "audit"
    wrapper.write_text("""
import json, subprocess, sys
from pathlib import Path
report=Path(sys.argv[1])
def check():
    with subprocess.Popen([sys.executable,*sys.argv[2:]],stdin=sys.stdin.buffer,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE) as child:
        for line in child.stdout:
            try:
                obj=json.loads(line)
                assert obj.get("jsonrpc")=="2.0" and "PRIVATE_SENTINEL" not in str(obj)
            except Exception:
                report.write_text("unexpected stdout")
                raise
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
        stderr=child.stderr.read()
        report.write_text("sensitive" if b"PRIVATE_SENTINEL" in stderr else "ok")
check()
""")
    params = server(tmp_path / "cfg")
    params.args = [str(wrapper), str(audit), *params.args]

    async def run():
        async with Client(params, read_timeout_seconds=10) as client:
            await client.list_tools()
            await invoke(
                client,
                "context_get",
                {"task": "PRIVATE_SENTINEL", "phase": "invalid"},
                "INVALID_REQUEST",
            )
            await invoke(client, "project_status")

    asyncio.run(run())
    assert audit.read_text() == "ok"


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_stdio_overflow_is_a_safe_error_with_a_usable_query(service, tmp_path, mode):
    from .support import approve

    mid = approve(service, service.capture(create(service)))

    async def run():
        async with Client(
            server(tmp_path / "cfg"), mode=mode, read_timeout_seconds=12
        ) as client:
            reply = await client.call_tool(
                "context_get", {"task": "retry", "phase": "plan", "token_budget": 1}
            )
            result = reply.structured_content
            assert reply.is_error and result["error_code"] == "MANDATORY_CONTEXT_OVERFLOW"
            assert result["safe_message"] and result["trace_id"] and not result["retryable"]
            assert not result["coverage"]["complete"]
            page = await invoke(client, "memory_query", result["coverage"]["mandatory_query"])
            assert page["items"][0]["memory_id"] == mid

    asyncio.run(run())
