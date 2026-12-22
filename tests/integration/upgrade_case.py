"""Explicit v3 to v4 gate. Needs an empty test PG database and real local retrieval."""

import json
import os
import subprocess
import sys
from pathlib import Path

import psycopg

from cairn import atlas
from cairn.safety import digest

OLD = "4d63de4e36c2ba8d5988d3c5b76ed99ed63cbe5b"
G1 = "da4e3daa98df4916fc369b126d074ac0627724cd"


def test_real_pre_wiki_index_receipts_and_both_archive_formats(repo, tmp_path):
    assert atlas.configured()
    dsn = os.environ["CAIRN_TEST_MIGRATION_DSN"]
    with psycopg.connect(dsn) as db:
        # Never migrate an existing installation from this gate.
        assert db.execute("SELECT to_regnamespace('cairn_v1')").fetchone() == (None,)
    root = Path(__file__).resolve().parents[2]
    cfg = tmp_path / "config"
    old_atlas = os.environ["CAIRN_TEST_ATLAS_ORIGINAL_ROOT"]
    assert (
        subprocess.check_output(["git", "-C", old_atlas, "rev-parse", "HEAD"]).decode().strip()
        == atlas.BUILD_BASE
    )
    assert not os.getenv("CAIRN_RERANK_ENV")

    def source(commit):
        checkout = tmp_path / commit
        checkout.mkdir()
        tar = subprocess.check_output(["git", "-C", root, "archive", commit, "src/cairn"])
        subprocess.run(["tar", "-xf", "-", "-C", checkout], input=tar, check=True)
        return checkout / "src"

    old_src, g1_src = source(OLD), source(G1)

    def cli(*args, src=None, data=None, error=None):
        env = {**os.environ, "CAIRN_DSN": dsn}
        if src:
            env["CAIRN_ATLAS_ROOT"] = old_atlas
        launcher = [sys.executable, "-I", "-B"]
        if src:
            launcher += [
                "-c",
                "import sys,runpy; sys.path.insert(0,sys.argv.pop(1)); "
                "import cairn; assert cairn.__file__.startswith(sys.path[0]+'/cairn/'); "
                "runpy.run_module('cairn.cli',run_name='__main__')",
                str(src),
            ]
        else:
            launcher += ["-m", "cairn.cli"]
        p = subprocess.run(
            [*launcher, "--config", cfg, *args],
            env=env,
            capture_output=True,
            input=json.dumps(data).encode(),
            timeout=960,
        )
        if error:
            assert p.returncode == 1 and json.loads(p.stderr)["error_code"] == error
            return None
        assert p.returncode == 0, (args[0], p.returncode)
        return json.loads(p.stdout)

    cli(
        "project",
        "bind",
        "--project",
        "shop",
        "--workspace",
        "old",
        "--repo",
        repo,
        "--home",
        tmp_path / "data",
        src=old_src,
    )
    assert cli("migrate", src=old_src) == {"schema_version": 3}
    status = cli("status", src=old_src)
    ref = cli("source", "design.md", src=old_src)
    req = dict(
        project_id="shop",
        workspace_id="old",
        change_id="prior",
        idempotency_key="oldkey",
        expected_memory_revision=status["memory_revision"],
        code_snapshot=status["code_snapshot"],
        summary="Pre-Wiki handoff",
        operations=[
            dict(
                op="create",
                record=dict(
                    kind="LESSON",
                    title="Retry identity",
                    body="Keep the batch ID on retry.",
                    conditions=["When repeating a batch"],
                    exceptions=["A separate import needs a new ID."],
                    sources=[dict(ref, kind="design_document", source_id="contract")],
                ),
            )
        ],
    )
    original = cli("capture", "-", src=old_src, data=req)
    assert original["durability"] == "COMMITTED" and "wiki_results" not in original
    job = cli("archive", "create", "--project", "shop", "--key", "legacy", src=old_src)
    assert job["verified"]
    old_report = cli("archive", "verify", job["archive_id"], src=old_src)
    before = cli("index", "sync", src=old_src)
    assert before["pipeline"] == atlas.PIPELINE and before["documents"] == 1
    query = dict(task="retry a batch ID", phase="review", token_budget=32000)
    prior = cli("context", "-", src=old_src, data=query)
    # Body, conditions and exceptions each have their own authoritative parent.
    assert not prior["degradation_reasons"] and len(prior["supporting_documents"]) == 3
    parts = [d["content"] for d in prior["supporting_documents"]]
    assert all(
        any(part in text for text in parts)
        for part in [
            "Keep the batch ID on retry.",
            "When repeating a batch",
            "A separate import needs a new ID.",
        ]
    )
    receipt = cli("change-get", "oldkey", src=old_src)
    assert receipt["index_status"] == "READY"

    stale = cli("status")
    assert "MEMORY_NOT_READY" in stale["degradation_reasons"]
    blocked = dict(
        req,
        expected_memory_revision=stale["memory_revision"],
        idempotency_key="denied",
        change_id="denied",
    )
    cli("capture", "-", data=blocked, error="MEMORY_NOT_READY")
    assert cli("status")["memory_revision"] == receipt["memory_revision"]
    for _ in range(2):
        assert cli("migrate") == {"schema_version": 4}
    assert cli("repair")["projected_memory_revision"] == receipt["memory_revision"]
    assert cli("capture", "-", data=req) == cli("change-get", "oldkey") == receipt
    assert cli("archive", "verify", job["archive_id"]) == old_report
    restored = cli("archive", "restore", job["archive_id"], "--target", tmp_path / "v3")
    assert (
        restored["status"] == "RESTORED"
        and restored["snapshot_sha256"] == old_report["snapshot_sha256"]
    )
    # No index sync here. Both retrieval and the immutable publication must survive.
    current = cli("context", "-", data=query)
    assert current["lessons"] == prior["lessons"] and not current["degradation_reasons"]
    assert (
        current["indexed_memory_revision"]
        == prior["indexed_memory_revision"]
        == original["memory_revision"]
    )
    assert not current.get("rerank_trace") and len(current["supporting_documents"]) == 3
    for doc, previous in zip(
        current["supporting_documents"], prior["supporting_documents"], strict=True
    ):
        assert doc["document_kind"] == "memory"
        assert doc["scores"]["rerank_score"] is not None
        for key in (
            "document_id",
            "revision_id",
            "content",
            "sources",
            "record_version",
            "retrieval_chunk_ids",
            "context_id",
        ):
            assert doc[key] == previous[key]
    record = current["lessons"][0]
    wiki = dict(
        op="create",
        page_id="binding",
        title="Retry identity",
        kind="workflow",
        scope={},
        sections=[
            dict(
                section_id="retry",
                title="Batch ID",
                body="Reuse the batch ID.\n\n保留批次标识。",
            )
        ],
        references=[
            dict(
                memory_id=record["memory_id"],
                record_version=record["record_version"],
                source_ids=["contract"],
            )
        ],
    )
    next_req = {
        **req,
        "expected_memory_revision": original["memory_revision"],
        "change_id": "page",
        "idempotency_key": "page",
        "operations": [],
        "wiki_changes": [wiki],
    }
    g1 = cli("capture", "-", src=g1_src, data=next_req)
    page = cli("wiki", "get", "binding", src=g1_src)
    assert page["page"]["sections"] == wiki["sections"]
    g1_job = cli("archive", "create", "--project", "shop", "--key", "g1", src=g1_src)
    g1_report = cli("archive", "verify", g1_job["archive_id"], src=g1_src)
    assert g1_report["wiki_pages"] == 1 and g1_report == cli(
        "archive", "verify", g1_job["archive_id"]
    )
    assert cli("wiki", "get", "binding") == page
    assert cli("capture", "-", data=next_req) == g1
    target = tmp_path / "g1-root"
    restored_page = cli("archive", "restore", g1_job["archive_id"], "--target", target)
    assert restored_page["snapshot_sha256"] == g1_report["snapshot_sha256"]
    assert restored_page["semantic_index"] == "REBUILD_REQUIRED"
    # After the no-rebuild compatibility checks, add only the G1 Wiki section.
    promoted = cli("index", "sync")
    assert promoted["built_documents"] == promoted["reused_documents"] == 1
    mixed = cli("context", "-", data=query)
    assert not mixed["degradation_reasons"]
    assert mixed["wiki_context"][0]["body"] == wiki["sections"][0]["body"]
    assert {
        d["document_id"]
        for d in mixed["supporting_documents"]
        if d["document_kind"] == "memory"
    } == {doc["document_id"]}
    assert cli("wiki", "get", "binding")["index_status"] == "READY"
    cfg = tmp_path / "restored"
    cli(
        "project",
        "bind",
        "--project",
        "shop",
        "--workspace",
        "old",
        "--repo",
        repo,
        "--home",
        target,
    )
    assert cli("wiki", "get", "binding") == page
    assert cli("change-get", "oldkey")["payload_hash"] == original["payload_hash"]
    print(
        json.dumps(
            dict(
                legacy=OLD,
                wiki_origin=G1,
                pin=atlas.ATLAS_COMMIT,
                receipt=receipt["receipt_id"],
                legacy_report=digest(old_report),
                g1_report=digest(g1_report),
                original_generation=before["generation"],
                document_id=doc["document_id"],
                context_ids=[d["context_id"] for d in current["supporting_documents"]],
                page_version=page["page"]["page_version"],
                index_rebuilt=False,
                subsequent_sync=promoted,
            )
        )
    )
