"""End-to-end demo with a disposable business repo, a real MCP server and PostgreSQL."""

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from mcp import Client, StdioServerParameters

FIXTURES = Path(__file__).resolve().parent
CLI = Path(sys.executable).with_name("cairn")
MODULES = {"modules": ["imports"], "paths": [], "concepts": []}

# A private subprocess, never a switch exposed by the production CLI or MCP.
INTERRUPT = """
import os
from pathlib import Path
from cairn.archives import Archives
from cairn.binding import load
from cairn.service import MemoryService
def interrupt(step):
    if step == "archive_building":
        os._exit(73)
Archives(MemoryService(load(Path(os.environ["CAIRN_CONFIG"])), fault=interrupt)).create(due_only=True)
"""


def show(step, **fields):
    print(json.dumps({"step": step, **fields}, ensure_ascii=False), flush=True)


async def call(client, tool, args=None, *, expect=None):
    reply = await client.call_tool(tool, args or {})
    value = reply.structured_content
    assert value == json.loads(reply.content[0].text)
    assert reply.is_error == bool(expect) and value.get("error_code") == expect, (
        tool,
        value.get("error_code"),
    )
    return value


async def context(client, task):
    status = await call(client, "project_status")
    pack = await call(
        client,
        "context_get",
        dict(
            task=task,
            phase="implement",
            scope=MODULES,
            include_proposals=True,
            code_snapshot=status["code_snapshot"],
            token_budget=32000,
        ),
    )
    assert pack["coverage"]["complete"] and not pack["conflicts"]
    assert pack["memory_revision"] == status["committed_memory_revision"]
    assert pack["degradation_reasons"] == ["INDEX_UNAVAILABLE"]
    return pack


class Demo:
    def __init__(self, root):
        self.root = root
        self.repo = root / "imports"
        self.repo.mkdir()
        self.config = root / "original.json"
        self.base = dict(
            PATH=os.environ["PATH"],
            HOME=str(root),
            LANG="C.UTF-8",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
        )

    def env(self):
        return dict(
            **self.base,
            CAIRN_CONFIG=str(self.config),
            CAIRN_DSN=os.environ["CAIRN_DSN"],
            CAIRN_ARCHIVE_CLOSURES="3",
        )

    def session(self):
        server = StdioServerParameters(
            command=str(CLI), args=["serve", "--transport", "stdio"], env=self.env()
        )
        return Client(server, read_timeout_seconds=30)

    def cli(self, *args):
        output = subprocess.run([CLI, *args], env=self.env(), capture_output=True, timeout=60)
        if output.returncode:
            failure = json.loads(output.stderr)
            raise RuntimeError(f"{args[0]} failed with {failure['error_code']}")
        return json.loads(output.stdout)

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", self.repo, *args], env=self.base, timeout=20
        )

    def implement(self, step, files, checks=()):
        for name in files:
            shutil.copyfile(FIXTURES / name, self.repo / name)
        for check in checks:
            subprocess.run(
                [sys.executable, "-B", check],
                check=True,
                cwd=self.repo,
                env=self.base,
                timeout=20,
            )
        self.git("add", "--", *files)
        self.git("commit", "-qm", step)
        return self.git("rev-parse", "HEAD").decode().strip()

    def bind(self, home):
        self.cli(
            "project",
            "bind",
            "--project",
            "imports",
            "--workspace",
            "dev",
            "--repo",
            self.repo,
            "--home",
            home,
        )

    def source(self, path, kind):
        return {**self.cli("source", path), "kind": kind, "source_id": "src", "symbol": None}

    async def capture(self, client, key, **fields):
        status = await call(client, "project_status")
        snapshot = status["code_snapshot"]
        assert not snapshot["dirty_patch_sha256"] and not snapshot["untracked_manifest_sha256"]
        request = dict(
            project_id="imports",
            workspace_id="dev",
            change_id=key,
            idempotency_key=key,
            expected_memory_revision=status["committed_memory_revision"],
            code_snapshot=snapshot,
            **fields,
        )
        receipt = await call(client, "change_capture", request)
        assert receipt["durability"] == "COMMITTED" and receipt["projection_status"] == "READY"
        assert await call(client, "change_capture", request) == receipt
        checked = self.cli("closure", "check", "--key", key, "--change-id", key)
        assert checked["receipt_id"] == receipt["receipt_id"]
        return receipt

    async def first_rule(self):
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Cairn Demo")
        self.git("config", "user.email", "demo@example.invalid")
        files = ["contract.md", "ledger.py", "check_ledger.py"]
        head = self.implement("F1", files, ["check_ledger.py"])
        self.bind(self.root / "data")
        assert self.cli("migrate")["schema_version"] == 3
        self.cli("repair")
        _, body, condition, exception = (
            (self.repo / "contract.md").read_text().strip().split("\n\n")
        )
        rule = dict(
            kind="BUSINESS_RULE",
            title="幂等导入",
            body=body,
            conditions=[condition],
            exceptions=[exception],
            relations=[],
            scope=MODULES,
            sources=[self.source("contract.md", "design_document")],
        )
        async with self.session() as client:
            initial = await context(client, "确立导入接口约定")
            assert not initial["mandatory_constraints"]
            rcpt = await self.capture(
                client,
                "F1",
                summary="导入按批次号去重",
                changed_paths=files,
                operations=[dict(op="create", record=rule)],
                test_evidence=[self.source("check_ledger.py", "test")],
            )
            assert rcpt["knowledge_effect"] == "PROPOSED"
            assert not (await context(client, "核验批准前状态"))["mandatory_constraints"]
            protocol = client.protocol_version
        # A trusted, scripted operator only for this disposable fixture.
        (pid,) = rcpt["proposal_ids"]
        item = self.cli("proposal", "show", pid)
        proposal = item["proposal"]
        assert proposal["publish_to"] == "workspace" and proposal["state"] == "pending"
        assert all(proposal["record"][k] == value for k, value in rule.items())
        decision = self.cli(
            "proposal",
            "approve",
            pid,
            "--digest",
            item["proposal_digest"],
            "--expected-revision",
            rcpt["memory_revision"],
        )
        assert decision["decision"] == "approved"
        show(
            "F1",
            protocol=protocol,
            code=head,
            effect=rcpt["knowledge_effect"],
            receipt=rcpt["receipt_id"],
            rule=decision["memory_id"],
            decision="approved",
        )
        return decision["memory_id"]

    async def retry(self, mid):
        async with self.session() as client:
            pack = await context(client, "处理响应丢失后的重试")
            (rule,) = pack["mandatory_constraints"]
            assert rule["memory_id"] == mid and rule["lifecycle"] == "accepted"
            assert "batch_id" in rule["body"] and rule["conditions"] and rule["exceptions"]
            assert rule["sources"][0] == self.source("contract.md", "design_document")
            files = ["retries.py", "check_retries.py"]
            head = self.implement("F2", files, ["check_ledger.py", "check_retries.py"])
            fact = dict(
                kind="IMPLEMENTATION_FACT",
                title="超时重试",
                body="客户端以相同 batch_id 和内容重试一次。",
                scope=MODULES,
                sources=[self.source("retries.py", "code")],
                relations=[dict(type="applies_to", target_id=mid, source_ids=["src"])],
            )
            rcpt = await self.capture(
                client,
                "F2",
                summary="为超时的导入增加一次重试",
                changed_paths=files,
                test_evidence=[self.source("check_retries.py", "test")],
                operations=[dict(op="create", record=fact)],
            )
            assert rcpt["knowledge_effect"] == "UPDATED"
        show(
            "F2",
            code=head,
            recovered_rule=rule["body"],
            receipt=rcpt["receipt_id"],
            retry_test="passed",
            effect=rcpt["knowledge_effect"],
        )
        return rule, rcpt

    async def replacement(self, rule, previous):
        async with self.session() as client:
            (fact,) = (await context(client, "检查重试实现"))["implementation_facts"]
            assert fact["memory_id"] == previous["accepted_ids"][0]
            assert await call(client, "change_get", {"idempotency_key": "F2"}) == previous
            head = self.implement("F3", ["proposed.md"])
            draft = dict(
                kind="BUSINESS_RULE",
                title="按订单去重",
                body=(self.repo / "proposed.md").read_text().split("\n\n")[1],
                scope=MODULES,
                sources=[self.source("proposed.md", "requirement")],
            )
            rcpt = await self.capture(
                client,
                "F3",
                summary="提出新的去重键",
                changed_paths=["proposed.md"],
                operations=[
                    dict(
                        op="propose_supersession",
                        target_id=rule["memory_id"],
                        expected_record_version=rule["record_version"],
                        record=draft,
                    )
                ],
            )
            assert rcpt["knowledge_effect"] == "PROPOSED" and not rcpt["accepted_ids"]
            view = await context(client, "检查新提案是否改变现有约束")
            assert view["mandatory_constraints"] == [rule]
            assert not view["implementation_facts"]  # F2 was exact to its own commit.
            (pending,) = view["proposals"]
            assert pending["proposal_id"] == rcpt["proposal_ids"][0]
            assert pending["effective"] is False and pending["record"]["body"] == draft["body"]
            assert pending["record"]["relations"][0]["target_id"] == rule["memory_id"]
        show(
            "F3",
            code=head,
            effect=rcpt["knowledge_effect"],
            receipt=rcpt["receipt_id"],
            active=rule["memory_id"],
            pending=pending["proposal_id"],
            effective=pending["effective"],
        )
        return pending

    async def inspect(self, rule, pending):
        async with self.session() as client:
            view = await context(client, "复核适用规则、来源和回执")
            assert view["mandatory_constraints"] == [rule] and view["proposals"] == [pending]
            rules = await call(client, "memory_query", {"mandatory_only": True})
            assert rules["complete"] and rules["items"] == [rule]
            stored = await call(client, "memory_get", {"memory_id": rule["memory_id"]})
            assert stored["record"] == rule
            for source in (rule["sources"][0], pending["record"]["sources"][0]):
                original = self.git("show", source["code_commit"] + ":" + source["path"])
                assert hashlib.sha256(original).hexdigest() == source["content_sha256"]
            receipts = []
            for key in ("F1", "F2", "F3"):
                receipt = await call(client, "change_get", {"idempotency_key": key})
                assert receipt["change_id"] == key and receipt["durability"] == "COMMITTED"
                assert receipt["projection_status"] == "READY"
                receipts.append(receipt)
            await call(client, "change_get", {"idempotency_key": "later"}, expect="NOT_FOUND")
            return rules, receipts

    async def recover(self, rule, pending):
        before = await self.inspect(rule, pending)
        status = self.cli("archive", "status")
        assert status["closure_count"] == 3 and status["due_reasons"] == ["CLOSURES"]
        crash = subprocess.run(
            [sys.executable, "-I", "-c", INTERRUPT], env=self.env(), timeout=60
        )
        assert crash.returncode == 73
        job = self.cli("archive", "status")["job"]
        assert job["state"] == "BUILDING" and not job["verified"]
        archive_id = job["archive_id"]
        cutoff = job["cutoff_memory_revision"]
        assert cutoff == before[0]["memory_revision"]
        show("interrupted", exit=crash.returncode, state=job["state"], cutoff=cutoff)
        async with self.session() as client:
            later = await self.capture(
                client, "later", summary="归档期间的复核", noop_reason="复核未改变现有约束"
            )
            assert later["memory_revision"] != cutoff
        retry = self.cli("maintenance", "tick", "--due-only")
        assert retry["state"] == "PUBLISHED" and retry["verified"] and retry["attempts"] == 2
        assert retry["archive_id"] == archive_id and retry["cutoff_memory_revision"] == cutoff
        assert self.cli("archive", "status")["closures_since_archive"] == 1
        assert self.cli("maintenance", "tick", "--due-only")["state"] == "NOT_DUE"
        report = self.cli("archive", "verify", archive_id)
        assert report["status"] == "VERIFIED" and report["receipts"] == 3
        assert report["proposals"] == 2 and report["relations"] == 1
        show(
            "verified",
            archive=archive_id,
            attempts=retry["attempts"],
            cutoff=cutoff,
            receipts=report["receipts"],
            proposals=report["proposals"],
            relations=report["relations"],
            sources=report["source_references"],
            snapshot=report["snapshot_sha256"],
        )
        target = self.root / "recovered"
        target.mkdir(mode=0o700)
        recovered = self.cli("archive", "restore", archive_id, "--target", target)
        assert recovered == {
            **report,
            "status": "RESTORED",
            "activation": "EXPLICIT_BIND_REQUIRED",
        }
        assert self.cli("change-get", "later")["receipt_id"] == later["receipt_id"]
        self.config = self.root / "recovered.json"
        self.bind(target)
        assert await self.inspect(rule, pending) == before
        show(
            "restored",
            rule=rule["memory_id"],
            source=rule["sources"][0]["content_sha256"],
            cutoff=cutoff,
            receipts_equal=True,
            later_excluded=True,
            proposals_equal=True,
            projection=report["projection"],
            index=report["semantic_index"],
        )

    async def run(self):
        mid = await self.first_rule()
        assert self.cli("maintenance", "tick", "--due-only")["state"] == "NOT_DUE"
        rule, previous = await self.retry(mid)
        pending = await self.replacement(rule, previous)
        await self.recover(rule, pending)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--keep", action="store_true", help="Keep the new private demo directory"
    )
    args = parser.parse_args()
    if not __debug__ or not os.getenv("CAIRN_DSN"):
        parser.error(
            "Use Python without -O and set CAIRN_DSN for a disposable PostgreSQL database"
        )
    if args.keep:
        root = Path(tempfile.mkdtemp(prefix="cairn-demo-"))
        show("directory", path=str(root))
        asyncio.run(Demo(root).run())
    else:
        with tempfile.TemporaryDirectory(prefix="cairn-demo-") as root:
            asyncio.run(Demo(Path(root)).run())


if __name__ == "__main__":
    main()
