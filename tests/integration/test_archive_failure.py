"""Synthetic faults on dedicated, disposable Git stores and real PostgreSQL."""

import errno
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from cairn import store as storage
from cairn.archive_files import read_files
from cairn.archives import Archives
from cairn.binding import bind
from cairn.errors import CairnError
from cairn.safety import MAX_FILE, canonical
from cairn.service import MemoryService

from .support import create, request

CRASH = """
import sys,os
from pathlib import Path
from cairn.archives import Archives
from cairn.binding import load
from cairn.service import MemoryService
def interrupt(phase):
    if phase==sys.argv[2]:
        os._exit(73)
Archives(MemoryService(load(Path(sys.argv[1])),fault=interrupt)).create('request1')
"""


@pytest.mark.parametrize(
    ("phase", "state"),
    [
        ("archive_requested", "REQUESTED"),
        ("archive_pinned", "PINNED"),
        ("archive_building", "BUILDING"),
        ("archive_verifying", "VERIFYING"),
        ("archive_verified", "VERIFIED"),
        ("archive_renamed", "VERIFIED"),
        ("archive_published", "PUBLISHED"),
    ],
)
def test_process_exit_and_pinned_recovery(service, tmp_path, phase, state):
    archives = Archives(service)
    first = archives.create()
    initial = read_files(archives.root / first["archive_id"])
    cutoff = service.capture(request(service, "before", noop_reason="first")).memory_revision
    crashed = subprocess.run(
        [sys.executable, "-c", CRASH, str(tmp_path / "cfg"), phase], timeout=25
    )
    assert crashed.returncode == 73
    current = archives.status()
    assert current["job"]["state"] == state
    if state != "PUBLISHED":
        assert current["last_good"]["archive_id"] == first["archive_id"]
        assert current["closures_since_archive"] == 1
    service.capture(request(service, "after", noop_reason="second"))
    retry = archives.create("request1")
    assert retry["state"] == "PUBLISHED" and retry["cutoff_memory_revision"] == cutoff
    assert archives.verify(retry["archive_id"])["receipts"] == 1
    assert archives.status()["closures_since_archive"] == 1
    assert read_files(archives.root / first["archive_id"]) == initial
    assert len(list(archives.root.glob("arc-*"))) == 2
    with service.db.connection() as conn:
        assert conn.execute(
            "SELECT count(*) FROM cairn_v1.archive_catalog WHERE store_id=%s",
            (service.db.store_id,),
        ).fetchone() == (2,)


def test_concurrent_build_keeps_writer_live_and_deduplicates(service):
    started, release = Event(), Event()

    def pause(phase):
        if phase == "archive_building":
            started.set()
            assert release.wait(10)

    worker = Archives(MemoryService(service.bound, fault=pause))
    other = Archives(service)
    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(worker.create, "one")
        assert started.wait(10)
        try:
            concurrent = other.create("two")
            assert concurrent["busy"] and concurrent["state"] == "BUILDING"
            service.capture(request(service, "update", noop_reason="race"))
        finally:
            release.set()
        final = future.result(timeout=12)
    assert final["archive_id"] == concurrent["archive_id"]
    assert other.create("two")["archive_id"] == final["archive_id"]
    assert other.verify(final["archive_id"])["receipts"] == 0
    assert other.status()["closures_since_archive"] == 1


def test_disk_full_and_corrupt_staging_never_advance(service):
    arch = Archives(service)
    first = arch.create()
    service.capture(request(service, "now", noop_reason="second"))
    for point, code in (
        ("archive_building", "ARCHIVE_STORAGE_FULL"),
        ("archive_verifying", "ARCHIVE_CORRUPT"),
        ("archive_verified", "ARCHIVE_CORRUPT"),
    ):

        def stop(phase, match=point):
            if phase != match:
                return
            if match == "archive_building":
                raise OSError(errno.ENOSPC, "injected")
            next(arch.root.glob(".staging-*/payload/manifest.json")).write_bytes(b"{}")

        with pytest.raises(CairnError, match=code):
            Archives(MemoryService(service.bound, fault=stop)).create("second")
        status = arch.status()
        assert status["job"]["state"] == "FAILED" and status["job"]["last_error"] == code
        assert status["last_good"]["archive_id"] == first["archive_id"]
        assert status["closures_since_archive"] == 1
        assert len(list(arch.root.glob("arc-*"))) == 1
        assert arch.verify(first["archive_id"])["status"] == "VERIFIED"
    retried = arch.create(due_only=True)
    assert retried["attempts"] == 4 and retried["state"] == "PUBLISHED"


@pytest.mark.parametrize(
    "damage",
    [
        "bundle",
        "checksum",
        "path",
        "extra",
        "symlink",
        "hardlink",
        "permissions",
        "oversize",
        "report",
    ],
)
def test_damaged_archive_refused_before_target_publication(service, tmp_path, damage):
    arch = Archives(service)
    first = arch.create()
    service.capture(create(service, "fact", kind="IMPLEMENTATION_FACT"))
    aid = arch.create("later")["archive_id"]
    folder = arch.root / aid
    if damage == "bundle":
        (folder / "source.bundle").write_bytes(b"bad")
    if damage == "checksum":
        (folder / "checksums.sha256").write_bytes(b"")
    if damage == "path":
        manifest = json.loads((folder / "manifest.json").read_bytes())
        manifest["objects"][0]["path"] = "../outside"
        (folder / "manifest.json").write_bytes(canonical(manifest))
    if damage == "extra":
        (folder / "snapshot/extra").write_bytes(b"no")
    if damage == "symlink":
        (folder / "snapshot/project.json").rename(tmp_path / "outside")
        (folder / "snapshot/project.json").symlink_to(tmp_path / "outside")
    if damage == "hardlink":
        os.link(folder / "source.bundle", tmp_path / "outside")
    if damage == "permissions":
        (folder / "source.bundle").chmod(0o644)
    if damage == "oversize":
        with (folder / "snapshot/project.json").open("wb") as f:
            f.truncate(MAX_FILE + 1)
    if damage == "report":
        (folder / "verification.json").write_bytes(b"{}")
    target = tmp_path / "copy"
    with pytest.raises(CairnError, match="ARCHIVE_CORRUPT"):
        arch.verify(aid)
    assert not arch.status(aid)["job"]["verified"]
    assert arch.status()["last_good"]["archive_id"] == first["archive_id"]
    with pytest.raises(CairnError, match="ARCHIVE_CORRUPT"):
        arch.restore(aid, target)
    assert not target.exists()
    assert arch.verify(first["archive_id"])["receipts"] == 0


def test_reject_outside_approval_scope_and_nonempty_targets(service, tmp_path, repo):
    arch = Archives(service)
    aid = arch.create()["archive_id"]
    other = Archives(
        MemoryService(bind(tmp_path / "alt", tmp_path / "alt-home", repo, "shop", "dev"))
    )
    with pytest.raises(CairnError, match="NOT_FOUND"):
        other.verify(aid)
    for guessed in ("../unused", "arc-unknown"):
        with pytest.raises(CairnError):
            arch.restore(guessed, tmp_path / "restore")
    target = tmp_path / "nonempty"
    target.mkdir()
    (target / "keep").write_text("preserve")
    link = tmp_path / "link"
    link.symlink_to(target)
    for bad in [
        link,
        target,
        repo / "recovery",
        tmp_path / "home" / "unsafe",
        target / ".." / "elsewhere",
    ]:
        with pytest.raises(CairnError, match="SCOPE_DENIED"):
            arch.restore(aid, bad)
    assert (target / "keep").read_text() == "preserve"


def test_restore_interruption_rolls_back_target_projection(service, tmp_path):
    arch = Archives(service)
    aid = arch.create()["archive_id"]
    target = tmp_path / "empty"
    target.mkdir()

    def stop(phase):
        if phase == "restore_verified":
            raise OSError(errno.ENOSPC, "simulated")

    with pytest.raises(CairnError, match="ARCHIVE_STORAGE_FULL"):
        Archives(MemoryService(service.bound, fault=stop)).restore(aid, target)
    assert not list(target.iterdir())
    assert arch.restore(aid, target)["status"] == "RESTORED"


def test_historical_sensitive_value_is_rejected_even_after_removal(service, monkeypatch):
    store = service.store
    # Model an older writer that did not enforce the current scanner.
    name = "evidence/legacy.json"
    with monkeypatch.context() as patch:
        patch.setattr(storage, "scan", lambda data: None)
        store.publish(store.head(), {name: canonical({"password": "example-only"})})
        store.publish(store.head(), {name: None})
    assert name not in store.read(store.head())
    arch = Archives(service)
    with pytest.raises(CairnError, match="SECRET_DETECTED"):
        arch.create()
    assert arch.status()["last_good"] is None
    assert not list(arch.root.glob("arc-*"))


def test_restore_reapplies_tightened_scanner_and_invalidates_catalog(
    service, monkeypatch, tmp_path
):
    from cairn import history

    archives = Archives(service)
    prior = archives.create()
    service.capture(request(service, "legacy", noop_reason="newly-sensitive"))
    job = archives.create()
    original = history.scan

    def tightened(data):
        if b"newly-sensitive" in data:
            raise CairnError("SECRET_DETECTED")
        original(data)

    monkeypatch.setattr(history, "scan", tightened)
    with pytest.raises(CairnError, match="SECRET_DETECTED"):
        archives.restore(job["archive_id"], tmp_path / "refused")
    assert not (tmp_path / "refused").exists()
    state = archives.status(job["archive_id"])
    assert not state["job"]["verified"]
    assert state["last_good"]["archive_id"] == prior["archive_id"]


def test_recovery_cannot_nest_in_other_archives_homes_or_bare_stores(service, tmp_path, repo):
    other_root = tmp_path / "alt-home"
    other = Archives(
        MemoryService(bind(tmp_path / "other-config", other_root, repo, "shop", "peer"))
    )
    prior = other.create()
    folder = other.root / prior["archive_id"]
    arch = Archives(service)
    job = arch.create()
    for parent in [
        folder,
        folder / "snapshot",
        other_root,
        other.bound.store.path,
        other.bound.store.directory,
    ]:
        with pytest.raises(CairnError, match="SCOPE_DENIED"):
            arch.restore(job["archive_id"], parent / "nested")
        assert not (parent / "nested").exists()
    assert other.verify(prior["archive_id"])["status"] == "VERIFIED"


@pytest.mark.parametrize("operation", ["verify", "restore"])
@pytest.mark.parametrize("second_verifier", [True, False])
def test_old_read_cannot_resurrect_known_corruption(
    service, tmp_path, operation, second_verifier
):
    archives = Archives(service)
    job = archives.create()
    aid = job["archive_id"]
    path = archives.root / aid / "manifest.json"
    original = path.read_bytes()
    started, release = Event(), Event()

    def pause(phase):
        if phase in {"before_reverified", "restore_verified"}:
            started.set()
            assert release.wait(15)

    delayed = Archives(MemoryService(service.bound, fault=pause))
    target = tmp_path / "restore"
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = (
            pool.submit(delayed.verify, aid)
            if operation == "verify"
            else pool.submit(delayed.restore, aid, target)
        )
        assert started.wait(12)
        try:
            path.write_bytes(b"{}")
            if second_verifier:
                with pytest.raises(CairnError, match="ARCHIVE_CORRUPT"):
                    archives.verify(aid)
                # Even if the data is put back, the first verification predates
                # the failure and cannot be used to clear it.
                path.write_bytes(original)
        finally:
            release.set()
        with pytest.raises(
            CairnError, match="REVISION_CONFLICT" if second_verifier else "ARCHIVE_CORRUPT"
        ):
            future.result(timeout=10)
    assert not target.exists()
    state = archives.status()
    assert not state["job"]["verified"] and state["last_good"] is None
    assert state["job"]["last_error"] == "ARCHIVE_CORRUPT"
    path.write_bytes(original)
    assert archives.verify(aid)["status"] == "VERIFIED"
    assert archives.status()["job"]["verified"]


def test_status_has_one_control_snapshot_during_invalidation(service, monkeypatch):
    from cairn import archive_jobs

    archives = Archives(service)
    job = archives.create()
    original = archive_jobs.schedule

    def status_during_change(*args):
        result = original(*args)
        (archives.root / job["archive_id"] / "verification.json").write_bytes(b"{}")
        with pytest.raises(CairnError):
            archives.verify(job["archive_id"])
        return result

    with monkeypatch.context() as patch:
        patch.setattr(archive_jobs, "schedule", status_during_change)
        report = archives.status()
        assert (
            report["job"]["verified"] and report["last_good"]["archive_id"] == job["archive_id"]
        )
    new = archives.status()
    assert not new["job"]["verified"] and new["last_good"] is None


def test_resumed_verification_rechecks_disk_before_registering(service):
    arch = Archives(service)
    good = arch.create()
    service.capture(request(service, "another", noop_reason="next"))

    def stop(phase):
        if phase == "archive_renamed":
            raise RuntimeError("crash")

    with pytest.raises(RuntimeError, match="crash"):
        Archives(MemoryService(service.bound, fault=stop)).create("second")
    pending = arch.status()["job"]
    assert pending["state"] == "VERIFIED"

    def damage(phase):
        if phase == "before_archive_publish":
            (arch.root / pending["archive_id"] / "verification.json").write_bytes(b"{}")

    with pytest.raises(CairnError, match="ARCHIVE_CORRUPT"):
        Archives(MemoryService(service.bound, fault=damage)).create("second")
    result = arch.status()
    assert result["last_good"]["archive_id"] == good["archive_id"]
    assert result["job"]["state"] == "FAILED" and not result["job"]["verified"]
    with pytest.raises(CairnError, match="NOT_FOUND"):
        arch.verify(pending["archive_id"])
