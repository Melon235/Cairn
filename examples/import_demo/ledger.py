"""F1. A small persistent import service with an idempotent operation."""

import sqlite3
from contextlib import closing
from pathlib import Path


def import_batch(database: Path, batch_id: str, payload: bytes) -> int:
    if not batch_id:
        raise ValueError("A batch ID is required")
    with closing(sqlite3.connect(database)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS imports ("
            "id INTEGER PRIMARY KEY, batch_id TEXT NOT NULL UNIQUE, payload BLOB NOT NULL)"
        )
        db.execute(
            "INSERT INTO imports(batch_id,payload) VALUES(?,?) "
            "ON CONFLICT(batch_id) DO NOTHING",
            (batch_id, payload),
        )
        row_id, stored = db.execute(
            "SELECT id,payload FROM imports WHERE batch_id=?", (batch_id,)
        ).fetchone()
        if stored != payload:
            raise ValueError("A batch ID cannot identify a different payload")
        return row_id
