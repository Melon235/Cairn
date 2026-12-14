"""Only verified publications advance the clock and feature count."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .archive_models import ArchivePolicy, Pin
from .db import Connection, Database
from .errors import CairnError, require
from .views import Files


def clock() -> datetime:
    return datetime.now(UTC)


def schedule(
    db: Database, conn: Connection, files: Files, now: datetime, policy: ArchivePolicy
) -> dict[str, Any]:
    row = conn.execute(
        "SELECT j.archive_id,j.pin,c.scheduled_at,c.published_at FROM cairn_v1.archive_catalog c "
        "JOIN cairn_v1.archive_jobs j USING (store_id,archive_id) WHERE c.store_id=%s AND "
        "(SELECT event FROM cairn_v1.archive_events e WHERE e.store_id=c.store_id "
        "AND e.archive_id=c.archive_id AND e.event IN ('PUBLISHED','REVERIFIED','VERIFY_FAILED','RESTORED') "
        "ORDER BY event_id DESC LIMIT 1) <> 'VERIFY_FAILED' "
        # Success can be out of order. Preserve cutoff progress, then take
        # the latest successful clock tick across policies at that cutoff.
        "ORDER BY max(j.sequence_id) OVER (PARTITION BY j.pin->>'cutoff_memory_revision') DESC,"
        "c.scheduled_at DESC,j.sequence_id DESC LIMIT 1",
        (db.store_id,),
    ).fetchone()
    created = datetime.fromisoformat(json.loads(files["project.json"])["created_at"])
    closures = sum(name.startswith("receipts/") for name in files)
    since = closures
    start = created
    last = None
    if row:
        pin = Pin.model_validate(row[1])
        require(
            pin.identifier == row[0]
            and isinstance(row[2], datetime)
            and isinstance(row[3], datetime),
            "ARCHIVE_CORRUPT",
        )
        assert isinstance(row[2], datetime) and isinstance(row[3], datetime)
        start = row[2]
        since -= pin.closure_count
        require(since >= 0, "ARCHIVE_CORRUPT")
        last = dict(
            archive_id=pin.identifier,
            cutoff_memory_revision=pin.cutoff_memory_revision,
            published_at=row[3].astimezone(UTC).isoformat(),
        )
    due_at = start.astimezone(UTC) + timedelta(days=policy.days)
    reasons = []
    if now >= due_at:
        reasons.append("INTERVAL")
    if since >= policy.closures:
        reasons.append("CLOSURES")
    return dict(
        archive_due=bool(reasons),
        due_reasons=reasons,
        closure_count=closures,
        closures_since_archive=since,
        next_due_at=due_at.isoformat(),
        next_due_local=due_at.astimezone(ZoneInfo(policy.timezone)).isoformat(),
        last_good=last,
        policy=policy.model_dump(),
    )


def due_hint(db: Database, files: Files) -> bool | None:
    try:
        with db.connection() as conn:
            return bool(
                schedule(db, conn, files, clock(), ArchivePolicy.configured())["archive_due"]
            )
    except (CairnError, KeyError, ValueError, TypeError):
        return None
