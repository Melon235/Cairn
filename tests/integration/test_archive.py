"""End-to-end Git, real PostgreSQL, no semantic dependency."""

import asyncio
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta

import pytest
from mcp import Client

from cairn.archive_files import read_files
from cairn.archive_models import ArchiveManifest, ArchivePolicy
from cairn.archives import Archives
from cairn.binding import bind
from cairn.context import MemoryQuery, QueryService
from cairn.errors import CairnError
from cairn.service import MemoryService
from cairn.views import all_views

from .support import approve, create, modify, request
from .test_mcp import invoke, server


def _cli(config, *args, **env):
    process = subprocess.run(
        [sys.executable, "-m", "cairn.cli", "--config", str(config), *args],
        capture_output=True,
        env=os.environ | env,
        timeout=30,
        text=True,
    )
    assert process.returncode == 0, process.stderr
    return json.loads(process.stdout)


def test_all_channels_history_proposals_edges_and_receipts(service, tmp_path, repo):
    main = approve(service, service.capture(create(service, "baseline", publish_to="main")))
    status = service.status()
    service.rebase(status["memory_revision"], status["code_snapshot"]["head_commit"])
    peer = MemoryService(bind(tmp_path / "peer", tmp_path / "home", repo, "shop", "peer"))
    peer.capture(create(peer, "peer-write", kind="LESSON", conditions=["retry"]))
    rule = service.read().view.records[main]
    next_id = approve(
        service,
        service.capture(
            modify(
                service,
                rule,
                "replace",
                op="propose_supersession",
                body="Use a stable client-generated ID",
            )
        ),
    )
    replacement = service.read().view.records[next_id]
    final = approve(
        service,
        service.capture(
            modify(
                service,
                replacement,
                "replace2",
                op="propose_supersession",
                body="Keep the tenant and batch identity.",
            )
        ),
    )
    service.capture(
        create(
            service,
            "fact",
            kind="IMPLEMENTATION_FACT",
            relations=[{"type": "applies_to", "target_id": final, "source_ids": ["src"]}],
        )
    )
    candidate = service.capture(create(service, "proposal", title="Unapproved")).proposal_ids[0]
    service.capture(request(service, "format", noop_reason="format only"))
    old = service.read()
    old_query = QueryService(service).query(MemoryQuery(mandatory_only=True))
    old_peer = QueryService(peer).query(MemoryQuery())
    arch = Archives(service)
    job = arch.create("manual")
    aid = job["archive_id"]
    assert job["state"] == "PUBLISHED" and job["verified"]
    assert old.revision == job["cutoff_memory_revision"] == service.store.head()
    payload = read_files(arch.root / aid)
    manifest = ArchiveManifest.model_validate_json(payload["manifest.json"])
    assert set(manifest.channels) == {"main", "ws/dev", "ws/peer"}
    assert manifest.closure_count == 7 and len(manifest.workspaces) == 2
    assert manifest.policy.auto_delete is False
    assert "checksums.sha256" not in payload["checksums.sha256"].decode()
    assert "verification.json" in payload["checksums.sha256"].decode()
    assert not {"checksums.sha256", "manifest.json", "verification.json"} & {
        e.path for e in manifest.objects
    }
    assert all(not name.endswith("design.md") for name in payload)
    verified = arch.verify(aid)
    assert verified["receipts"] == 7 and verified["proposals"] == 4
    assert verified["relations"] == 3 and verified["source_references"] == 1
    assert verified == json.loads(payload["verification.json"])
    assert arch.create("manual")["archive_id"] == aid
    service.capture(request(service, "later", noop_reason="after cutoff"))
    assert arch.create("manual")["archive_id"] == aid
    assert arch.status()["closures_since_archive"] == 1
    target = tmp_path / "restored"
    target.mkdir()
    report = arch.restore(aid, target)
    assert report["status"] == "RESTORED" and report["semantic_index"] == "REBUILD_REQUIRED"
    assert (
        report["activation"] == "EXPLICIT_BIND_REQUIRED"
        and report["code_compatibility"] == "RECHECK_ON_BIND"
    )
    new = MemoryService(bind(tmp_path / "new", target, repo, "shop", "dev"))
    assert new.status()["projected_memory_revision"] == old.revision
    assert new.store.read(old.revision) == old.files
    assert new.proposal(candidate) == service.proposal(candidate)
    assert all_views(new.store, new.read().files) == all_views(service.store, old.files)
    assert QueryService(new).query(MemoryQuery(mandatory_only=True)) == old_query
    assert [i["memory_id"] for i in old_query["items"]] == [final]
    restored_peer = MemoryService(bind(tmp_path / "other", target, repo, "shop", "peer"))
    assert QueryService(restored_peer).query(MemoryQuery()) == old_peer
    for original, copied, key in [
        (service, new, "replace"),
        (peer, restored_peer, "peer-write"),
        (service, new, "format"),
    ]:
        assert (
            original.change_get(key).memory_revision == copied.change_get(key).memory_revision
        )
        assert original.change_get(key).receipt_id == copied.change_get(key).receipt_id
    with pytest.raises(CairnError, match="NOT_FOUND"):
        new.change_get("later")
    newer = arch.create("subsequent")
    assert newer["archive_id"] != aid
    assert arch.verify(newer["archive_id"])["receipts"] == 8
    assert read_files(arch.root / aid) == payload
    (repo / "design.md").write_text("uncommitted change")
    assert not QueryService(new).query(MemoryQuery(kinds=("IMPLEMENTATION_FACT",)))["items"]


def test_utc_seven_days_idle_recheck_and_thirty_closures(service):
    origin = datetime.fromisoformat(
        json.loads(service.read().files["project.json"])["created_at"]
    )
    current = origin + timedelta(days=7, microseconds=-1)
    archives = Archives(
        service, policy=ArchivePolicy(timezone="Asia/Shanghai"), now=lambda: current
    )
    assert archives.status()["next_due_local"].endswith("+08:00")
    assert archives.create(due_only=True)["state"] == "NOT_DUE"
    current += timedelta(microseconds=1)
    assert archives.status()["due_reasons"] == ["INTERVAL"]
    first = archives.create(due_only=True)
    assert archives.create(due_only=True)["state"] == "NOT_DUE"
    current += timedelta(days=35)
    duplicate = archives.create(due_only=True)
    assert (
        duplicate["archive_id"] == first["archive_id"]
        and duplicate["last_event"] == "REVERIFIED"
    )
    assert archives.create(due_only=True)["state"] == "NOT_DUE"
    for i in range(30):
        req = request(service, f"c{i}", noop_reason="format")
        receipt = service.capture(req)
        assert receipt.archive_due == (i == 29)
        if i == 0:
            assert service.capture(req) == receipt
    assert service.status()["archive_due"] is True
    assert archives.status()["due_reasons"] == ["CLOSURES"]
    assert archives.status()["closures_since_archive"] == 30
    second = archives.create(due_only=True)
    assert second["archive_id"] != first["archive_id"] and second["attempts"] == 1
    assert archives.status()["closures_since_archive"] == 0
    assert service.change_get("c29").archive_due is False
    assert archives.status()["archive_due"] is False


def test_authorized_mcp_queues_then_offline_cli_tick(service, tmp_path):
    config = tmp_path / "cfg"
    params = server(config)
    params.env["CAIRN_ALLOW_ARCHIVE_REQUEST"] = "1"

    async def queue():
        async with Client(params) as client:
            args = {"kind": "full_snapshot", "idempotency_key": "weekly"}
            job = await invoke(client, "archive_request", args)
            assert job["state"] == "REQUESTED" and not job["verified"]
            assert await invoke(client, "archive_request", args) == job
            await invoke(
                client, "archive_request", args | {"target": "/untrusted"}, "INVALID_REQUEST"
            )
            return job

    queued = asyncio.run(queue())
    service.capture(request(service, "new", noop_reason="later"))
    done = _cli(config, "maintenance", "tick", "--due-only")
    assert done["state"] == "PUBLISHED" and done["archive_id"] == queued["archive_id"]
    assert (
        done["cutoff_memory_revision"]
        == queued["cutoff_memory_revision"]
        != service.store.head()
    )

    async def check():
        async with Client(params) as client:
            state = await invoke(client, "archive_status", {"job_id": queued["job_id"]})
            assert state["job"]["verified"] and state["job"]["state"] == "PUBLISHED"
            assert state["closures_since_archive"] == 1

    asyncio.run(check())
    due = _cli(config, "maintenance", "tick", "--due-only", CAIRN_ARCHIVE_CLOSURES="1")
    assert due["state"] == "PUBLISHED" and due["archive_id"] != done["archive_id"]
    assert _cli(config, "archive", "verify", due["archive_id"])["status"] == "VERIFIED"


def test_recovery_after_loss_of_original_source_and_business_checkout(service, tmp_path, repo):
    service.capture(create(service, kind="IMPLEMENTATION_FACT"))
    config = tmp_path / "cfg"
    job = _cli(config, "archive", "create", "--project", "shop", "--key", "milestone")
    service.store.path.rename(tmp_path / "unavailable-source")
    repo.rename(tmp_path / "offline-code")
    aid = job["archive_id"]
    assert _cli(config, "archive", "verify", aid)["status"] == "VERIFIED"
    report = _cli(config, "archive", "restore", aid, "--target", str(tmp_path / "replacement"))
    assert report["status"] == "RESTORED" and report["code_compatibility"] == "RECHECK_ON_BIND"


def test_same_cutoff_policy_roundtrip_reuses_latest_success_time(service):
    current = datetime.fromisoformat(
        json.loads(service.read().files["project.json"])["created_at"]
    )
    a = Archives(service, policy=ArchivePolicy(days=1), now=lambda: current)
    first = a.create()
    current += timedelta(minutes=15)
    b = Archives(service, policy=ArchivePolicy(days=2), now=lambda: current)
    second = b.create()
    assert first["archive_id"] != second["archive_id"]
    current += timedelta(days=9)
    assert a.create(due_only=True)["archive_id"] == first["archive_id"]
    assert a.status()["last_good"]["archive_id"] == first["archive_id"]
    assert a.create(due_only=True)["state"] == "NOT_DUE"


def test_prior_code_sources_and_original_producer_survive_upgrade(
    service, repo, monkeypatch, tmp_path
):
    from cairn import archive_verify

    first = service.capture(create(service, "original", kind="LESSON", conditions=["before"]))
    old = service.read().view.records[first.accepted_ids[0]]
    (repo / "design.md").write_text("Changed guidance")
    subprocess.run(["git", "-C", str(repo), "commit", "-am", "new source"], check=True)
    service.capture(modify(service, old, "revision", conditions=["after"]))
    new = service.read().view.records[old.memory_id]
    archives = Archives(service)
    aid = archives.create()["archive_id"]
    data = read_files(archives.root / aid)
    manifest = ArchiveManifest.model_validate_json(data["manifest.json"])
    assert {s.code_commit for s in manifest.external_references} == {
        old.code_commit,
        new.code_commit,
    }
    assert old.code_commit != new.code_commit
    monkeypatch.setattr(archive_verify, "__version__", "0.1.1")
    monkeypatch.setattr(archive_verify, "ATLAS_COMMIT", "f" * 40)
    assert archives.verify(aid)["source_references"] == 2
    assert archives.restore(aid, tmp_path / "other-release")["status"] == "RESTORED"
    assert read_files(archives.root / aid) == data


def test_failed_job_cannot_starve_a_new_due_cutoff(service):
    import errno

    policy = ArchivePolicy(closures=1)

    def stop(phase):
        if phase == "archive_building":
            raise OSError(errno.ENOSPC, "injected")

    arch = Archives(service, policy=policy)
    older = arch.request("old")
    with pytest.raises(CairnError, match="ARCHIVE_STORAGE_FULL"):
        Archives(MemoryService(service.bound, fault=stop), policy=policy).run(
            older["archive_id"]
        )
    latest = service.capture(request(service, "later", noop_reason="format"))
    new = arch.create(due_only=True)
    assert (
        new["cutoff_memory_revision"] == latest.memory_revision and new["state"] == "PUBLISHED"
    )
    assert arch.create(due_only=True)["state"] == "NOT_DUE"
    assert arch.create("old")["cutoff_memory_revision"] == older["cutoff_memory_revision"]
    assert arch.status()["last_good"]["archive_id"] == new["archive_id"]
