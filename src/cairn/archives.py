"""Pin, build, independently restore, verify and atomically publish a full snapshot."""

import errno
import tempfile
import zlib
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import psycopg

from .archive_files import (
    checksum_file,
    container_digest,
    publish_directory,
    read_files,
    write_files,
)
from .archive_jobs import ArchiveJobs
from .archive_models import ArchivePolicy, Pin, Verification
from .archive_verify import build, verify_in
from .binding import mark_data_root
from .db import Connection, Database
from .errors import CairnError, require
from .history import BAD
from .safety import canonical, private_dir, safe_path
from .schedule import clock

if TYPE_CHECKING:
    from .service import MemoryService

_FORMAT_ERRORS = (
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    OverflowError,
    RecursionError,
    zlib.error,
)
_HANDLED = (*_FORMAT_ERRORS, CairnError, OSError, psycopg.Error)


def failure(error: Exception) -> CairnError:
    if isinstance(error, CairnError) and error.code in {
        "MEMORY_NOT_READY",
        "SECRET_DETECTED",
        "ARCHIVE_STORAGE_FULL",
        "NOT_FOUND",
        "REVISION_CONFLICT",
    }:
        return error
    if isinstance(error, OSError) and error.errno in {errno.ENOSPC, errno.EDQUOT}:
        return CairnError("ARCHIVE_STORAGE_FULL", retryable=True)
    if isinstance(error, psycopg.Error):
        return CairnError("MEMORY_NOT_READY", retryable=True)
    return CairnError(BAD)


def _managed(path: Path) -> bool:
    # Existing homes, including pre-marker deployments, bare Git stores,
    # worktrees and independently copied complete packages are off limits.
    return (
        (path / ".cairn-home").exists()
        or (path / ".git").is_file()
        or (path / ".git" / "HEAD").is_file()
        or (
            (path / "HEAD").is_file()
            and (path / "objects").is_dir()
            and (path / "refs").is_dir()
        )
        or (
            (path / "project.lock").exists()
            and ((path / "source").is_dir() or (path / "archives").is_dir())
        )
        or ((path / "source.bundle").exists() and (path / "manifest.json").exists())
        or any(
            (lock.parent / "source" / "HEAD").is_file()
            for lock in (path / "projects").glob("*/project.lock")
        )
    )


class Archives(ArchiveJobs):
    def __init__(
        self,
        service: "MemoryService",
        *,
        policy: ArchivePolicy | None = None,
        now: Callable[[], datetime] = clock,
    ):
        super().__init__(service.db, policy=policy, now=now)
        self.fault = service.fault

    @property
    def root(self) -> Path:
        return safe_path(self.bound.store.directory / "archives")

    def create(self, key: str | None = None, *, due_only: bool = False) -> dict[str, Any]:
        job = self.request(key, due_only=due_only)
        if job is None:
            return {"state": "NOT_DUE", "archive_due": False}
        self.fault("archive_requested")
        return self.run(job["job_id"], refresh=due_only)

    def run(self, aid: str, *, refresh: bool = False) -> dict[str, Any]:
        with self.db.connection() as conn:
            # Separate session lease. Never hold the Git writer lock through
            # packing, fsck, projection reconstruction or a slow filesystem.
            lock = conn.execute(
                "SELECT pg_try_advisory_lock(hashtextextended(%s,1))", ("archives/" + self.sid,)
            ).fetchone()
            pin, job = self.lookup(conn, aid)
            if not lock or not lock[0]:
                return {**job, "busy": True}
            if job["state"] == "PUBLISHED":
                self._registered(conn, pin, job["container_sha256"], refresh=refresh)
                return self.lookup(conn, aid)[1]
            try:
                self.transition(conn, aid, "PINNED")
                self.fault("archive_pinned")
                root = private_dir(self.root)
                destination = safe_path(root / aid)
                if destination.exists():
                    # A previous worker died between rename and catalog commit.
                    row = conn.execute(
                        "SELECT verified_digest FROM cairn_v1.archive_jobs "
                        "WHERE store_id=%s AND archive_id=%s",
                        (self.sid, aid),
                    ).fetchone()
                    require(row and isinstance(row[0], str), BAD)
                    assert row
                    checksum = str(row[0])
                    self.transition(conn, aid, "VERIFYING")
                    self._check(conn, pin, checksum)
                    self.transition(conn, aid, "VERIFIED", checksum=checksum)
                else:
                    checksum = self._produce(conn, pin, root, destination)
                # A resumed verification may have read the package minutes
                # ago. Both paths must re-read the actual publication folder.
                self.fault("before_archive_publish")
                require(container_digest(read_files(destination)) == checksum, BAD)
                self.publish(conn, pin, checksum)
            except _HANDLED as exc:
                error = failure(exc)
                self.transition(conn, aid, "FAILED", error=error.code)
                raise error from None
            self.fault("archive_published")
            return self.lookup(conn, aid)[1]

    def _produce(self, conn: Connection, pin: Pin, root: Path, destination: Path) -> str:
        aid = pin.identifier
        self.transition(conn, aid, "BUILDING")
        self.fault("archive_building")
        payload = build(self.bound.store, pin)
        with tempfile.TemporaryDirectory(dir=root, prefix=".staging-") as temporary:
            stage = Path(temporary) / "payload"
            write_files(stage, payload)
            self.transition(conn, aid, "VERIFYING")
            self.fault("archive_verifying")
            observed = read_files(stage)
            require(observed == payload, BAD)
            report = verify_in(observed, pin, self.bound, conn, Path(temporary) / "proof")
            payload["verification.json"] = canonical(report)
            payload["checksums.sha256"] = checksum_file(payload)
            write_files(
                stage, {key: payload[key] for key in ("verification.json", "checksums.sha256")}
            )
            checksum = container_digest(payload)
            require(read_files(stage) == payload, BAD)
            self.transition(conn, aid, "VERIFIED", checksum=checksum)
            self.fault("archive_verified")
            require(container_digest(read_files(stage)) == checksum, BAD)
            publish_directory(stage, destination)
            self.fault("archive_renamed")
            return checksum

    def _check(self, conn: Connection, pin: Pin, checksum: str) -> Verification:
        data = read_files(self.root / pin.identifier)
        with tempfile.TemporaryDirectory() as scratch:
            return verify_in(
                data, pin, self.bound, conn, Path(scratch), expected_digest=checksum
            )

    def _last_failure(self, conn: Connection, aid: str) -> int:
        row = conn.execute(
            "SELECT COALESCE(max(event_id),0) FROM cairn_v1.archive_events "
            "WHERE store_id=%s AND archive_id=%s AND event='VERIFY_FAILED'",
            (self.sid, aid),
        ).fetchone()
        assert row and isinstance(row[0], int)
        return row[0]

    def _lock_job(self, conn: Connection, aid: str) -> None:
        row = conn.execute(
            "SELECT state FROM cairn_v1.archive_jobs WHERE store_id=%s AND archive_id=%s FOR UPDATE",
            (self.sid, aid),
        ).fetchone()
        require(row == ("PUBLISHED",), BAD)

    def _failed(self, conn: Connection, aid: str, error: CairnError) -> None:
        if error.code in {BAD, "SECRET_DETECTED"}:
            with conn.transaction():
                self._lock_job(conn, aid)
                self.event(conn, aid, "VERIFY_FAILED", error.code)

    def _accept(
        self, conn: Connection, aid: str, checksum: str, observed: int, event: str
    ) -> None:
        # A successful check of an older copy cannot supersede a newly
        # observed failure. Serialise only the final registration boundary.
        self._lock_job(conn, aid)
        require(self._last_failure(conn, aid) == observed, "REVISION_CONFLICT")
        try:
            require(container_digest(read_files(self.root / aid)) == checksum, BAD)
        except _HANDLED as exc:
            raise failure(exc) from None
        self.event(conn, aid, event)

    def _registered(
        self, conn: Connection, pin: Pin, checksum: str, *, refresh: bool = False
    ) -> Verification:
        observed = self._last_failure(conn, pin.identifier)
        try:
            report = self._check(conn, pin, checksum)
            self.fault("before_reverified")
            with conn.transaction():
                self._accept(conn, pin.identifier, checksum, observed, "REVERIFIED")
                if refresh:
                    # An unchanged cutoff advances time only after a new proof.
                    conn.execute(
                        "UPDATE cairn_v1.archive_catalog SET scheduled_at=%s "
                        "WHERE store_id=%s AND archive_id=%s",
                        (self.at(), self.sid, pin.identifier),
                    )
        except _HANDLED as exc:
            error = failure(exc)
            self._failed(conn, pin.identifier, error)
            raise error from None
        return report

    def verify(self, aid: str) -> dict[str, Any]:
        with self.db.connection() as conn:
            pin, job = self.lookup(conn, aid)
            require(job["state"] == "PUBLISHED", "NOT_FOUND")
            return self._registered(conn, pin, job["container_sha256"]).model_dump(mode="json")

    def _empty_target(self, target: Path) -> Path:
        target = safe_path(target)
        home = safe_path(Path(self.bound.home))
        repo = self.bound.repo
        require(
            target.parent.is_dir()
            and ".git" not in target.parts
            and not target.is_relative_to(home)
            and not home.is_relative_to(target)
            and not target.is_relative_to(repo)
            and not repo.is_relative_to(target)
            and not any(_managed(p) for p in target.parents)
        )
        if target.exists():
            require(target.is_dir() and not any(target.iterdir()))
        return target

    def restore(self, aid: str, target: Path) -> dict[str, Any]:
        target = self._empty_target(target)
        restored = self.bound.model_copy(update={"home": str(target)})
        target_db = Database(restored)
        with self.db.connection() as conn:
            pin, job = self.lookup(conn, aid)
            require(job["state"] == "PUBLISHED", "NOT_FOUND")
            checksum = job["container_sha256"]
            observed = self._last_failure(conn, aid)
            try:
                data = read_files(self.root / aid)
                require(container_digest(data) == checksum, BAD)
            except _HANDLED as exc:
                error = failure(exc)
                self._failed(conn, aid, error)
                raise error from None
            try:
                with (
                    tempfile.TemporaryDirectory(
                        dir=target.parent, prefix=".cairn-restore-"
                    ) as tmp,
                    conn.transaction(),
                ):
                    conn.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                        (target_db.store_id,),
                    )
                    self._empty_target(target)
                    require(target_db.watermark(conn) is None)
                    stage = private_dir(Path(tmp) / "home")
                    mark_data_root(stage)
                    report = verify_in(
                        data,
                        pin,
                        self.bound,
                        conn,
                        stage,
                        target_db=target_db,
                        expected_digest=checksum,
                    )
                    self.fault("restore_verified")
                    self._accept(conn, aid, checksum, observed, "RESTORED")
                    publish_directory(stage, self._empty_target(target), allow_empty=True)
                return {
                    **report.model_dump(mode="json"),
                    "status": "RESTORED",
                    "activation": "EXPLICIT_BIND_REQUIRED",
                }
            except _HANDLED as exc:
                if isinstance(exc, CairnError) and exc.code == "SCOPE_DENIED":
                    raise
                error = failure(exc)
                if not isinstance(exc, OSError):
                    self._failed(conn, aid, error)
                raise error from None
