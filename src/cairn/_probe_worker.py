"""Standalone isolated entrypoint. Invoked with python -I -S -B, never imported by planning."""

import asyncio
import hashlib
import json
import os
import resource
import sys
from collections import defaultdict
from typing import Any


def encode(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def pytest_cases(data: dict[str, Any]) -> dict[str, Any]:
    import pytest

    collected: list[str] = []
    phases: dict[str, list[tuple[str, str]]] = defaultdict(list)
    errors = []
    assertions: set[str] = set()

    class Reports:
        @staticmethod
        def pytest_collection_finish(session: Any) -> None:
            collected.extend(item.nodeid for item in session.items)

        @staticmethod
        def pytest_collectreport(report: Any) -> None:
            if report.failed or report.skipped:
                errors.append(True)

        @staticmethod
        def pytest_runtest_makereport(item: Any, call: Any) -> None:
            if (
                call.when == "call"
                and call.excinfo is not None
                and isinstance(call.excinfo.value, (AssertionError, pytest.fail.Exception))
            ):
                assertions.add(item.nodeid)

        @staticmethod
        def pytest_runtest_logreport(report: Any) -> None:
            phases[report.nodeid].append(
                (report.when, "skipped" if hasattr(report, "wasxfail") else report.outcome)
            )

    code = pytest.main(
        [
            "-c",
            "/dev/null",
            "--rootdir=/workspace",
            "-p",
            "no:cacheprovider",
            "-p",
            "no:terminal",
            "-p",
            "no:warnings",
            "--",
            *data["selectors"],
        ],
        plugins=[Reports()],
    )
    if (
        len(collected) > 512
        or len(set(collected)) != len(collected)
        or set(phases) - set(collected)
    ):
        raise ValueError
    outcomes = []
    owners = []
    for node in collected:
        (index,) = [
            i
            for i, s in enumerate(data["selectors"])
            if node == s or (node.startswith(s + "[") and node.endswith("]"))
        ]
        owners.append(index)
        parts = phases[node]
        status = "error"
        if parts == [("setup", "passed"), ("call", "passed"), ("teardown", "passed")]:
            status = "passed"
        elif ("call", "failed") in parts and node in assertions:
            status = "failed"
        elif any(p[1] == "skipped" for p in parts):
            status = "skipped"
        outcomes.append({"case": hashlib.sha256(node.encode()).hexdigest(), "status": status})
    return {
        "adapter": "pytest_minimum",
        "exit_code": int(code),
        "collection_ok": not errors,
        "outcomes": outcomes,
        "owners": owners,
    }


def fixture_cases(data: dict[str, Any]) -> dict[str, Any]:
    from pydantic import ValidationError

    from cairn.changes import ChangeRequest

    outcomes = []
    for key, case in data["cases"].items():
        try:
            ChangeRequest.model_validate(case)
        except ValidationError as err:
            detail = err.errors(include_url=False, include_context=False, include_input=False)[
                0
            ]
            outcomes.append(
                {
                    "id": key,
                    "accepted": False,
                    "error_type": detail["type"],
                    "error_location": detail["loc"],
                }
            )
        else:
            outcomes.append({"id": key, "accepted": True})
    return {"adapter": "request_fixture", "cases": outcomes}


async def inventory() -> dict[str, Any]:
    from mcp import Client, StdioServerParameters

    args = StdioServerParameters(
        command=sys.executable,
        args=["-I", "-B", "-S", "/worker.py", "serve"],
        env={"HOME": "/tmp", "CAIRN_ATLAS_WORKER_REUSE": "0"},
    )
    tools: dict[str, str] = {}
    cursor = None
    seen = set()
    async with Client(args, read_timeout_seconds=3) as client:
        for _ in range(16):
            page = await client.list_tools(cursor=cursor)
            for tool in page.tools:
                if tool.name in tools or len(tools) >= 128:
                    raise ValueError
                tools[tool.name] = hashlib.sha256(encode(tool.input_schema)).hexdigest()
            cursor = page.next_cursor
            if cursor is None:
                return {
                    "adapter": "mcp_inventory",
                    "protocol": client.protocol_version,
                    "tools": tools,
                    "complete": True,
                }
            if cursor in seen:
                raise ValueError
            seen.add(cursor)
    raise ValueError


def main() -> None:
    # Only the selected, read-only source copy is mounted. No editable-package .pth hooks.
    sys.path.extend(["/packages", "/workspace/src", "/workspace"])
    for category, limit in [
        (resource.RLIMIT_CPU, 30),
        (resource.RLIMIT_NOFILE, 128),
        (resource.RLIMIT_FSIZE, 1048576),
        (resource.RLIMIT_AS, 1073741824),
        (resource.RLIMIT_CORE, 0),
    ]:
        hard = resource.getrlimit(category)[1]
        cap = limit if hard == resource.RLIM_INFINITY else min(hard, limit)
        resource.setrlimit(category, (cap, cap))
    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        check_target()
        from cairn.server import serve

        asyncio.run(serve(None))  # type: ignore[arg-type]
        return
    data = json.load(sys.stdin)
    # Never interpret project stdout/stderr, including pytest's own text, as an observation.
    channel = os.dup(1)
    with open(os.devnull, "wb") as sink:
        os.dup2(sink.fileno(), 1)
        os.dup2(sink.fileno(), 2)
    if data["adapter"] == "pytest_minimum":
        result = pytest_cases(data)
    elif data["adapter"] == "request_fixture":
        check_target()
        result = fixture_cases(data)
    elif data["adapter"] == "mcp_inventory":
        result = asyncio.run(inventory())
    else:
        raise ValueError
    with os.fdopen(channel, "wb") as out:
        out.write(encode(result))


def check_target() -> None:
    # Avoid observing an unrelated installed copy when a source file is absent.
    import cairn

    if cairn.__file__ != "/workspace/src/cairn/__init__.py":
        raise ValueError


if __name__ == "__main__":
    main()
