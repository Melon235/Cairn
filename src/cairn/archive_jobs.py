"""Persistent local control plane. All changes are made in short PG transactions."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from psycopg.types.json import Jsonb

from .archive_models import ArchivePolicy, Pin
from .db import Connection, Database
from .errors import CairnError, require
from .history import BAD
from .safety import checked_id, digest
from .schedule import clock, schedule


class ArchiveJobs:
    def __init__(
        self,
        db: Database,
        *,
        policy: ArchivePolicy | None = None,
        now: Callable[[], datetime] = clock,
    ):
        self.db = db
        self.bound = db.bound
        self.sid = db.store_id
        self.policy = policy or ArchivePolicy.configured()
        self.clock = now

    def at(self) -> datetime:
        current = self.clock()
        require(current.tzinfo is not None, "INVALID_REQUEST")
        return current.astimezone(UTC)

    def event(self, conn: Connection, aid: str, event: str, error: str | None = None) -> None:
        conn.execute(
            "INSERT INTO cairn_v1.archive_events "
            "(store_id,archive_id,event,recorded_at,error_code) VALUES (%s,%s,%s,%s,%s)",
            (self.sid, aid, event, self.at(), error),
        )

    def transition(
        self,
        conn: Connection,
        aid: str,
        state: str,
        *,
        checksum: str | None = None,
        error: str | None = None,
    ) -> None:
        with conn.transaction():
            cursor = conn.execute(
                "UPDATE cairn_v1.archive_jobs SET state=%s,attempts=attempts+%s,last_error=%s,"
                "verified_digest=COALESCE(%s,verified_digest) "
                "WHERE store_id=%s AND archive_id=%s AND state <> 'PUBLISHED'",
                (state, int(state == "BUILDING"), error, checksum, self.sid, aid),
            )
            require(cursor.rowcount == 1, BAD)
            self.event(conn, aid, state, error)

    def publish(self, conn: Connection, pin: Pin, checksum: str) -> None:
        with conn.transaction():
            self.transition(conn, pin.identifier, "PUBLISHED", checksum=checksum)
            at = self.at()
            conn.execute(
                "INSERT INTO cairn_v1.archive_catalog "
                "(store_id,archive_id,container_sha256,published_at,scheduled_at) VALUES (%s,%s,%s,%s,%s)",
                (self.sid, pin.identifier, checksum, at, at),
            )

    def lookup(self, conn: Connection, aid: str) -> tuple[Pin, dict[str, Any]]:
        row = conn.execute(
            "SELECT j.pin,j.state,j.attempts,j.verified_digest,COALESCE(e.error_code,j.last_error),c.container_sha256,e.event "
            "FROM cairn_v1.archive_jobs j LEFT JOIN cairn_v1.archive_catalog c USING(store_id,archive_id) "
            "LEFT JOIN LATERAL (SELECT event,error_code FROM cairn_v1.archive_events a "
            "WHERE a.store_id=j.store_id AND a.archive_id=j.archive_id ORDER BY event_id DESC LIMIT 1) e ON true "
            "WHERE j.store_id=%s AND j.archive_id=%s",
            (self.sid, checked_id(aid)),
        ).fetchone()
        if not row:
            raise CairnError("NOT_FOUND")
        pin = Pin.model_validate(row[0])
        require(pin.identifier == aid and pin.project_id == self.bound.project_id, BAD)
        if row[1] == "PUBLISHED":
            require(row[5] and row[5] == row[3], BAD)
        return pin, dict(
            job_id=aid,
            archive_id=aid,
            state=row[1],
            attempts=row[2],
            cutoff_memory_revision=pin.cutoff_memory_revision,
            container_sha256=row[5],
            last_error=row[4],
            last_event=row[6],
            verified=row[1] == "PUBLISHED" and row[6] != "VERIFY_FAILED",
        )

    def pending(self, conn: Connection) -> str | None:
        row = conn.execute(
            "SELECT j.archive_id FROM cairn_v1.archive_jobs j WHERE j.store_id=%s "
            "AND j.state <> 'PUBLISHED' AND (j.state <> 'FAILED' OR NOT EXISTS ("
            "SELECT 1 FROM cairn_v1.archive_jobs later WHERE later.store_id=j.store_id "
            "AND later.state='PUBLISHED' AND later.sequence_id>j.sequence_id)) "
            "ORDER BY (j.state='FAILED'),CASE WHEN j.state='FAILED' THEN -j.sequence_id ELSE j.sequence_id END LIMIT 1",
            (self.sid,),
        ).fetchone()
        return str(row[0]) if row else None

    def status(self, aid: str | None = None) -> dict[str, Any]:
        with self.db.locked() as conn, conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            revision = self.bound.store.head()
            self.bound.workspace(revision, check_code=False)
            files = self.bound.store.read(revision)
            info = schedule(self.db, conn, files, self.at(), self.policy)
            pending = self.pending(conn)
            # A failed integrity check remains visible even when last_good
            # has fallen back to an earlier publication.
            latest = conn.execute(
                "SELECT j.archive_id FROM cairn_v1.archive_jobs j JOIN cairn_v1.archive_catalog c "
                "USING (store_id,archive_id) WHERE j.store_id=%s ORDER BY "
                "max(j.sequence_id) OVER (PARTITION BY j.pin->>'cutoff_memory_revision') DESC,"
                "c.scheduled_at DESC,j.sequence_id DESC LIMIT 1",
                (self.sid,),
            ).fetchone()
            requested = (
                aid if aid is not None else pending or (str(latest[0]) if latest else None)
            )
            return dict(
                **info,
                project_id=self.bound.project_id,
                committed_memory_revision=revision,
                pending_job_id=pending,
                job=self.lookup(conn, requested)[1] if requested else None,
            )

    def request(
        self, key: str | None = None, *, due_only: bool = False
    ) -> dict[str, Any] | None:
        # All workspaces share one immutable source history. REQUESTED already
        # stores a cutoff so a crash before PINNED cannot move the request.
        with self.db.locked() as conn, conn.transaction():
            revision = self.bound.store.head()
            self.bound.workspace(revision, check_code=False)
            key_hash = digest(checked_id(key)) if key is not None else None
            if key_hash:
                prior = conn.execute(
                    "SELECT archive_id FROM cairn_v1.archive_requests "
                    "WHERE store_id=%s AND key_digest=%s",
                    (self.sid, key_hash),
                ).fetchone()
                if prior:
                    return self.lookup(conn, str(prior[0]))[1]
            files = self.bound.store.read(revision)
            now = self.at()
            info = schedule(self.db, conn, files, now, self.policy)
            if due_only:
                pending = self.pending(conn)
                if pending:
                    previous = self.lookup(conn, pending)[1]
                    # A permanently failed old cutoff must not block a new
                    # due snapshot. Explicit retries always keep their pin.
                    if previous["state"] != "FAILED" or not info["archive_due"]:
                        return previous
                if not info["archive_due"]:
                    return None
            pin = Pin(
                project_id=self.bound.project_id,
                cutoff_memory_revision=revision,
                created_at=now.isoformat(),
                closure_count=info["closure_count"],
                policy=self.policy,
            )
            aid = pin.identifier
            inserted = conn.execute(
                "INSERT INTO cairn_v1.archive_jobs(store_id,archive_id,pin,state) "
                "VALUES (%s,%s,%s,'REQUESTED') ON CONFLICT(store_id,archive_id) DO NOTHING",
                (self.sid, aid, Jsonb(pin.model_dump(mode="json"))),
            )
            if inserted.rowcount:
                self.event(conn, aid, "REQUESTED")
            if key_hash:
                conn.execute(
                    "INSERT INTO cairn_v1.archive_requests VALUES (%s,%s,%s)",
                    (self.sid, key_hash, aid),
                )
            return self.lookup(conn, aid)[1]
