"""Independent non-Python MCP client. Explicit target, missing Node fails."""

import json
import os
import subprocess
import sys
from pathlib import Path

from .support import approve, create, draft, request

CLIENT = Path(__file__).parents[2] / "examples" / "read_context.mjs"


def test_node_legacy_read_and_unavailable(service, tmp_path):
    marker = "NONPUBLIC_EXAMPLE_MARKER"
    rule = approve(service, service.capture(create(service, body=marker)))
    head = service.store.head()

    def invoke(dsn, **args):
        result = subprocess.run(
            ["node", CLIENT],
            env={
                "PATH": os.environ["PATH"],
                "HOME": str(tmp_path),
                "CAIRN_BIN": str(Path(sys.executable).parent / "cairn"),
                "CAIRN_CONFIG": str(tmp_path / "cfg"),
                "CAIRN_DSN": dsn,
            },
            input=json.dumps(dict(task=marker, phase="plan", **args)),
            capture_output=True,
            text=True,
            timeout=40,
        )
        assert marker not in result.stdout + result.stderr
        return result

    data = invoke(os.environ["CAIRN_DSN"])
    assert data.returncode == 0, data.stderr
    result = json.loads(data.stdout)
    assert result["protocol"] == "2025-11-25" and result["tool_count"] == 8
    assert result["memory_revision"] == head and result["project_id"] == "shop"
    assert result["mandatory_ids"] == [rule] and result["coverage_complete"]
    failure = invoke("")
    assert (
        failure.returncode == 1
        and not failure.stdout
        and failure.stderr.strip() == "MEMORY_UNAVAILABLE"
    )
    assert service.store.head() == head
    proposals = service.capture(
        request(
            service,
            "page",
            operations=[
                {"op": "create", "record": draft(service, title=f"Rule {n}", body=marker)}
                for n in range(20)
            ],
        )
    )
    rules = {rule}
    for pid in proposals.proposal_ids:
        p = service.proposal(pid)
        rules.add(
            service.review(pid, p.proposal_digest, service.store.head(), approve=True)[
                "memory_id"
            ]
        )
    previous = service.store.head()
    overflow = invoke(os.environ["CAIRN_DSN"], token_budget=10)
    assert overflow.returncode == 2
    result = json.loads(overflow.stdout)
    assert (
        result["error_code"] == "MANDATORY_CONTEXT_OVERFLOW" and not result["coverage_complete"]
    )
    assert len(result["mandatory_ids"]) == 21 and set(result["mandatory_ids"]) == rules
    assert service.store.head() == previous
