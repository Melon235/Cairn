"""PostgreSQL projection. Callers hold the project file lock before the session lock."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from importlib.resources import files as resources

import psycopg
from psycopg.types.json import Jsonb

from .binding import Binding
from .errors import CairnError, require
from .models import MemoryRecord, Relation
from .pages import WikiState, page_path, parse_page
from .relations import Link
from .safety import canonical, digest
from .store import Failpoint, Store, is_wiki_path, no_fault
from .views import Files, Records, all_views, receipts

Connection = psycopg.Connection[tuple[object, ...]]


class Database:
    def __init__(self, bound: Binding, dsn: str | None = None) -> None:
        self.bound = bound
        self._dsn = dsn if dsn is not None else os.environ.get("CAIRN_DSN")
        self.store_id = digest([str(bound.store.directory), bound.project_id])

    @contextmanager
    def connection(self) -> Iterator[Connection]:
        if not self._dsn:
            raise CairnError("MEMORY_NOT_READY")
        try:
            with psycopg.connect(
                self._dsn,
                autocommit=True,
                connect_timeout=4,
                options="-c statement_timeout=30000 -c lock_timeout=10000",
            ) as conn:
                yield conn
        except psycopg.Error:
            raise CairnError("MEMORY_NOT_READY", retryable=True) from None

    def migrate(self) -> None:
        with self.connection() as conn, conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(176116289)")
            for name in (
                "001_projection.sql",
                "002_evidence.sql",
                "003_archives.sql",
                "004_wiki_pages.sql",
            ):
                migration = resources("cairn").joinpath(name).read_text(encoding="utf-8")
                conn.execute(psycopg.sql.SQL(migration))

    @contextmanager
    def locked(self) -> Iterator[Connection]:
        with self.bound.store.lock(), self.connection() as conn:
            conn.execute("SELECT pg_advisory_lock(hashtextextended(%s,0))", (self.store_id,))
            self.watermark(conn)  # Require the migration before any Git publication.
            yield conn

    def watermark(self, conn: Connection) -> str | None:
        # A v3 database may already have a matching revision. Require the
        # new migration before reporting readiness or moving the Git ref.
        conn.execute("SELECT latest_page_version,page_state FROM cairn_v1.wiki_pages LIMIT 0")
        row = conn.execute(
            "SELECT revision FROM cairn_v1.watermarks WHERE store_id=%s", (self.store_id,)
        ).fetchone()
        return str(row[0]) if row else None

    def wiki_states(
        self, conn: Connection, workspace_id: str, revision: str
    ) -> dict[str, WikiState]:
        require(workspace_id == self.bound.workspace_id)
        require(self.watermark(conn) == revision, "MEMORY_NOT_READY")
        result = {}
        for page_id, version, raw in conn.execute(
            "SELECT page_id,latest_page_version,page_state FROM cairn_v1.wiki_pages "
            "WHERE store_id=%s AND workspace_id=%s",
            (self.store_id, workspace_id),
        ):
            state = parse_page(
                page_path(workspace_id, str(page_id)), canonical(raw), self.bound.project_id
            )
            require(state.latest.page_version == version, "MEMORY_NOT_READY")
            result[str(page_id)] = state
        return result

    def wiki_state(
        self, conn: Connection, workspace_id: str, page_id: str, revision: str
    ) -> WikiState | None:
        return self.wiki_states(conn, workspace_id, revision).get(page_id)

    def records(self, conn: Connection, channel: str, revision: str) -> Records:
        require(self.watermark(conn) == revision, "MEMORY_NOT_READY")
        result: Records = {}
        for mid, version, raw in conn.execute(
            "SELECT memory_id,record_version,record FROM cairn_v1.records "
            "WHERE store_id=%s AND channel=%s ORDER BY memory_id",
            (self.store_id, channel),
        ):
            record = MemoryRecord.model_validate(raw)
            require(
                record.memory_id == mid and record.record_version == version, "MEMORY_NOT_READY"
            )
            result[record.memory_id] = record
        return result

    def links(self, revision: str, records: Records) -> list[Link]:
        """Use only this view's projected edges. Verify completeness as well as membership."""
        expected = {
            Link(mid, edge) for mid, record in records.items() for edge in record.relations
        }
        with self.locked() as conn:
            require(self.bound.store.head() == revision, "REVISION_CONFLICT")
            require(self.watermark(conn) == revision, "MEMORY_NOT_READY")
            rows = conn.execute(
                "SELECT source_id,edge_type,target_id,source_refs FROM cairn_v1.edges "
                "WHERE store_id=%s AND channel=%s ORDER BY source_id,edge_type,target_id",
                (self.store_id, "ws/" + self.bound.workspace_id),
            )
            try:
                links = [
                    Link(
                        str(mid),
                        Relation.model_validate(
                            {"type": kind, "target_id": target, "source_ids": refs}
                        ),
                    )
                    for mid, kind, target, refs in rows
                ]
            except ValueError:
                raise CairnError("MEMORY_NOT_READY") from None
        require(set(links) == expected and len(links) == len(expected), "MEMORY_NOT_READY")
        return links

    def project(
        self,
        conn: Connection,
        revision: str,
        files: Files,
        *,
        force: bool = False,
        fault: Failpoint = no_fault,
        source_store: Store | None = None,
    ) -> None:
        if not force and self.watermark(conn) == revision:
            return
        store = source_store or self.bound.store
        require(store.head() == revision, "REVISION_CONFLICT")
        views = all_views(store, files)
        pages = [
            parse_page(name, data, self.bound.project_id)
            for name, data in files.items()
            if is_wiki_path(name)
        ]
        require(all("ws/" + p.latest.workspace_id in views for p in pages), "MEMORY_NOT_READY")
        sid = self.store_id
        with conn.transaction():
            conn.execute("DELETE FROM cairn_v1.edges WHERE store_id=%s", (sid,))
            conn.execute("DELETE FROM cairn_v1.records WHERE store_id=%s", (sid,))
            conn.execute("DELETE FROM cairn_v1.receipts WHERE store_id=%s", (sid,))
            conn.execute("DELETE FROM cairn_v1.wiki_pages WHERE store_id=%s", (sid,))
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO cairn_v1.wiki_pages "
                    "(store_id,workspace_id,page_id,latest_page_version,page_state) "
                    "VALUES (%s,%s,%s,%s,%s)",
                    [
                        (
                            sid,
                            page.latest.workspace_id,
                            page.latest.page_id,
                            page.latest.page_version,
                            Jsonb(page.model_dump(mode="json")),
                        )
                        for page in pages
                    ],
                )
                cur.executemany(
                    "INSERT INTO cairn_v1.records VALUES (%s,%s,%s,%s,%s)",
                    [
                        (sid, channel, mid, r.record_version, Jsonb(r.model_dump(mode="json")))
                        for channel, items in views.items()
                        for mid, r in items.items()
                    ],
                )
                cur.executemany(
                    "INSERT INTO cairn_v1.edges VALUES (%s,%s,%s,%s,%s,%s)",
                    [
                        (sid, channel, mid, e.type, e.target_id, Jsonb(e.source_ids))
                        for channel, items in views.items()
                        for mid, r in items.items()
                        for e in r.relations
                    ],
                )
                cur.executemany(
                    "INSERT INTO cairn_v1.receipts VALUES (%s,%s,%s,%s,%s,%s)",
                    [
                        (
                            sid,
                            r.project_id,
                            r.key_digest,
                            r.change_id,
                            r.payload_hash,
                            Jsonb(r.model_dump(mode="json")),
                        )
                        for r in receipts(files)
                    ],
                )
            conn.execute(
                "INSERT INTO cairn_v1.outbox (store_id,revision) VALUES (%s,%s) "
                "ON CONFLICT DO NOTHING",
                (sid, revision),
            )
            conn.execute(
                "INSERT INTO cairn_v1.watermarks (store_id,project_id,revision) "
                "VALUES (%s,%s,%s) ON CONFLICT (store_id) DO UPDATE "
                "SET revision=excluded.revision,projected_at=now()",
                (sid, self.bound.project_id, revision),
            )
            fault("before_pg_commit")
        fault("after_pg_commit")
