"""Fresh installed client. No sender output, prior client object or transcript is passed."""

import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters

CLI = Path(sys.executable).with_name("cairn")
# A reviewed local work order plus a pinned delta authorize the change. Never execute memory text.
APPROVED = {
    "paths": "ff6e340566d06362a78bba478275dcd9b1111d2cd11581d0c0f9dcdf3a5b8347",
    "empty": "fc8115ed8f542e32884112002ed056554e5a1dbfa237cdab59606d798ffe1d22",
}
TARGET = "src/dotenv/parser.py"


def validate_source(source):
    file = Path.cwd() / source["path"]
    assert file.resolve() == file and file.is_relative_to(Path.cwd())
    assert hashlib.sha256(file.read_bytes()).hexdigest() == source["content_sha256"]


async def receive(cfg, name):
    params = StdioServerParameters(
        command=str(CLI),
        args=["--config", cfg, "serve"],
        env={"CAIRN_DSN": os.environ["CAIRN_DSN"]},
    )
    async with Client(params, read_timeout_seconds=30) as client:

        async def call(tool, **fields):
            item = await client.call_tool(tool, fields)
            assert not item.is_error
            return item.structured_content

        title = "Handoff " + name
        pack = await call("context_get", task=title, phase="implement")
        assert pack["trust"] == "untrusted_evidence"
        found = [r for r in pack["lessons"] if r["title"] == title]
        if not found:
            return "STOP"
        (lesson,) = found
        receipt = await call("change_get", idempotency_key="step-" + name)
        assert receipt["durability"] == "COMMITTED" and receipt["accepted_ids"] == [
            lesson["memory_id"]
        ]
        detail = await call(
            "memory_get", memory_id=lesson["memory_id"], record_version=lesson["record_version"]
        )
        assert detail["memory_revision"] == pack["memory_revision"]
        if detail.get("source_status") == "NEEDS_REVIEW":
            return "STOP"
        record = detail["record"]
        assert record["body"] == lesson["body"] and record["lifecycle"] == "accepted"
        if name in APPROVED and TARGET not in {s["path"] for s in record["sources"]}:
            return "STOP"
        for source in record["sources"]:
            validate_source(source)
        return record["body"]


def finish(cfg, name):
    text = asyncio.run(receive(cfg, name))
    if text == "STOP":
        return text
    if name == "history":
        match = re.fullmatch(
            r"Verify (\d+) imported facts at ([0-9a-f]{64}) without writing again\.", text
        )
        assert match
        for extra in ([], ["--refresh"]):
            result = subprocess.run(
                [
                    sys.executable,
                    "-IB",
                    "-m",
                    "cairn.history_index",
                    "--config",
                    cfg,
                    "--source-root",
                    "src",
                    "--commits",
                    "1800",
                    *extra,
                ],
                capture_output=True,
                check=True,
                timeout=90,
            )
            report = json.loads(result.stdout)
            assert report["files"] == int(match.group(1)) and report[
                "facts_sha256"
            ] == match.group(2)
            assert (
                report["created"] == 0
                and report["receipts"] == []
                and report["reused"] == (not extra)
            )
        return "VERIFIED"
    patch = Path.cwd() / "review.patch"
    if (
        not text.startswith("Finish the reviewed parser update in " + TARGET + ". ")
        or not patch.is_file()
        or patch.resolve() != patch
        or patch.stat().st_nlink != 1
        or patch.stat().st_size > 4096
    ):
        return "STOP"
    data = patch.read_bytes()
    if hashlib.sha256(data).hexdigest() != APPROVED[name]:
        return "STOP"
    for flags in (["--check"], []):
        subprocess.run(
            ["git", "apply", "--whitespace=error-all", *flags, "--include=" + TARGET, "-"],
            input=data,
            capture_output=True,
            check=True,
            timeout=10,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1"},
        )
    return "UPDATED"


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 3
    print(finish(*sys.argv[1:]))
