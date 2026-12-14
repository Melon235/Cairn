"""Immutable Markdown generations, scoped retrieval and atomic index publication."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
from pydantic import Field, FiniteFloat

from . import atlas
from .db import Connection, Database
from .errors import CairnError, require
from .models import Commit, Digest, Id, MemoryRecord, Model
from .safety import atomic_write, canonical, digest, private_dir, safe_path, scan, sha
from .views import fingerprint

if TYPE_CHECKING:
    from .service import MemoryService, Snapshot

INDEX_LOCK = 181299715


class Hit(Model):
    context_id: Id
    sha256: Digest


class Document(Model):
    document_id: Id
    revision_id: Id
    hits: dict[Id, Hit] = Field(min_length=1)
    parents: dict[Id, Digest] = Field(min_length=1)


class Built(Model):
    pipeline: Digest
    documents: dict[str, Document]


class Entry(Model):
    memory_id: Id
    record_version: Digest
    sha256: Digest
    document: Document


class Publication(Model):
    namespace: Digest
    revision: Commit
    view_hash: Digest
    generation: Digest
    backend: Digest
    pipeline: Digest
    entries: dict[str, Entry]


class Parent(Model):
    document_id: Id
    revision_id: Id
    context_id: Id
    content: str
    retrieval_chunk_ids: tuple[Id, ...] = Field(min_length=1)
    scores: dict[str, FiniteFloat | None]


class Retrieved(Model):
    evidence: tuple[Parent, ...] = Field(max_length=5)
    mode: Literal["HYBRID"]
    ordering: Literal["RERANKER", "RRF"]
    dense_hits: int = Field(ge=0)
    bm25_hits: int = Field(ge=0)


@dataclass(frozen=True)
class TrustedRetrievalScope:
    revision: str
    view_hash: str
    records: tuple[MemoryRecord, ...]


@dataclass(frozen=True)
class Evidence:
    indexed_revision: str | None = None
    reasons: tuple[str, ...] = ("INDEX_UNAVAILABLE",)
    mode: str = "STRUCTURED"
    documents: tuple[dict[str, Any], ...] = ()


class EvidenceRetrievalPort(Protocol):
    def retrieve(self, query: str, scope: TrustedRetrievalScope) -> Evidence: ...


def markdown(record: MemoryRecord) -> bytes:
    sections = [f"# {record.title}", record.body]
    if record.conditions:
        sections.extend(["## Conditions", *record.conditions])
    if record.exceptions:
        sections.extend(["## Exceptions", *record.exceptions])
    data = ("\n\n".join(sections) + "\n").encode()
    scan(data)
    return data


def _namespace(db: Database) -> str:
    return digest([db.store_id, db.bound.project_id, db.bound.workspace_id])


def _name(namespace: str, generation: str, r: MemoryRecord) -> str:
    return digest([namespace, generation, r.memory_id, r.record_version]) + ".md"


def _verify(folder: Path, manifest: dict[str, str]) -> None:
    expected = canonical(manifest)
    require(safe_path(folder / "manifest.json").read_bytes() == expected, "INDEX_UNAVAILABLE")
    contents = safe_path(folder / "documents")
    require(
        {f.name: sha(safe_path(f).read_bytes()) for f in contents.iterdir()} == manifest,
        "INDEX_UNAVAILABLE",
    )


def _identity(name: str, content_hash: str, pipeline: str, doc: Document) -> None:
    did = "doc_" + digest({"relative_source_path": name})
    rid = "rev_" + digest(
        {"document_id": did, "content_hash": content_hash, "pipeline_fingerprint": pipeline}
    )
    require(
        (doc.document_id, doc.revision_id) == (did, rid)
        and all(h.context_id in doc.parents for h in doc.hits.values()),
        "INDEX_UNAVAILABLE",
    )


@contextmanager
def maintenance(db: Database) -> Iterator[Connection]:
    """Drain readers without holding the project writer or Git lock."""
    with db.connection() as conn:
        conn.execute("SET statement_timeout='200s'")
        conn.execute("SET lock_timeout='195s'")
        conn.execute("SELECT pg_advisory_lock(%s)", (INDEX_LOCK,))
        yield conn


def _create(service: "MemoryService", state: "Snapshot") -> Publication:
    db = service.db
    records = state.view.applicable(state.code)
    namespace = _namespace(db)
    generation = digest(uuid4().hex)
    root = private_dir(service.store.directory / "exports")
    pending = private_dir(root / ("pending-" + generation))
    files = private_dir(pending / "documents")
    sources = {_name(namespace, generation, r): r for r in records.values()}
    manifest = {}
    for name, record in sources.items():
        data = markdown(record)
        manifest[name] = sha(data)
        atomic_write(files / name, data, create=True)
    atomic_write(pending / "manifest.json", canonical(manifest), create=True)
    _verify(pending, manifest)
    folder = safe_path(root / generation)
    pending.rename(folder)
    service.fault("after_export")
    _verify(folder, manifest)
    target = atlas.backend()
    built = Built.model_validate(
        atlas.invoke(
            dict(action="build", directory=str(folder / "documents"), manifest=manifest)
        )
    )
    _verify(folder, manifest)
    require(
        built.pipeline == atlas.PIPELINE and set(built.documents) == set(manifest),
        "INDEX_UNAVAILABLE",
    )
    entries = {}
    for name, doc in built.documents.items():
        _identity(name, manifest[name], built.pipeline, doc)
        record = sources[name]
        entries[name] = Entry(
            memory_id=record.memory_id,
            record_version=record.record_version,
            sha256=manifest[name],
            document=doc,
        )
    return Publication(
        namespace=namespace,
        revision=state.revision,
        view_hash=fingerprint(records),
        generation=generation,
        backend=target,
        pipeline=built.pipeline,
        entries=entries,
    )


def sync(service: "MemoryService") -> dict[str, Any]:
    """One full generation. A concurrent capture simply leaves the new index behind."""
    db = service.db
    with maintenance(db) as conn:
        state = service.read()
        try:
            publication = _create(service, state)
        except (KeyError, OSError, ValueError, psycopg.Error):
            raise CairnError("INDEX_UNAVAILABLE") from None
        service.fault("before_index_publish")
        conn.execute(
            "INSERT INTO cairn_v1.evidence "
            "(store_id,workspace_id,revision,generation,view_hash,backend,mapping_hash,mapping) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (store_id, workspace_id) DO UPDATE SET "
            "revision=excluded.revision,generation=excluded.generation,view_hash=excluded.view_hash,"
            "backend=excluded.backend,mapping_hash=excluded.mapping_hash,mapping=excluded.mapping,published_at=now()",
            (
                db.store_id,
                service.bound.workspace_id,
                publication.revision,
                publication.generation,
                publication.view_hash,
                publication.backend,
                digest(publication),
                Jsonb(publication.model_dump(mode="json")),
            ),
        )
        return {
            "indexed_memory_revision": publication.revision,
            "generation": publication.generation,
            "documents": len(publication.entries),
            "pipeline": publication.pipeline,
        }


def publication(db: Database, conn: Connection) -> Publication | None:
    row = conn.execute(
        "SELECT revision,generation,view_hash,backend,mapping_hash,mapping "
        "FROM cairn_v1.evidence WHERE store_id=%s AND workspace_id=%s",
        (db.store_id, db.bound.workspace_id),
    ).fetchone()
    if not row:
        return None
    p = Publication.model_validate(row[-1])
    require(
        row[:-1] == (p.revision, p.generation, p.view_hash, p.backend, digest(p))
        and p.namespace == _namespace(db)
        and p.view_hash == digest({e.memory_id: e.record_version for e in p.entries.values()}),
        "INDEX_UNAVAILABLE",
    )
    return p


def _health(
    conn: Connection, p: Publication | None, revision: str, view_hash: str | None
) -> list[str]:
    reasons = []
    if p and (p.revision != revision or p.view_hash != view_hash):
        reasons.append("INDEX_LAG")
    lock = conn.execute("SELECT pg_try_advisory_lock_shared(%s)", (INDEX_LOCK,)).fetchone()
    if not lock or not lock[0]:
        reasons.append("ATLASRAG_MAINTENANCE")
    elif (
        not p
        or p.pipeline != atlas.PIPELINE
        or not atlas.configured()
        or p.backend != atlas.backend()
    ):
        reasons.append("INDEX_UNAVAILABLE")
    return reasons


def index_status(
    db: Database, revision: str, view_hash: str | None
) -> tuple[str | None, list[str]]:
    try:
        with db.connection() as conn:
            p = publication(db, conn)
            return p.revision if p else None, _health(conn, p, revision, view_hash)
    except (CairnError, ValueError, psycopg.Error):
        return None, ["INDEX_UNAVAILABLE"]


class AtlasEvidence:
    def __init__(self, db: Database):
        self.db = db

    def retrieve(self, query: str, scope: TrustedRetrievalScope) -> Evidence:
        p = None
        reasons = []
        try:
            with self.db.connection() as conn:
                p = publication(self.db, conn)
                reasons = _health(conn, p, scope.revision, scope.view_hash)
                if not p or set(reasons) - {"INDEX_LAG"}:
                    return Evidence(p.revision if p else None, tuple(reasons))
                return self._retrieve(p, query, scope, reasons)
        except (CairnError, ValueError, KeyError, TypeError, psycopg.Error, OSError):
            return Evidence(p.revision if p else None, tuple([*reasons, "INDEX_UNAVAILABLE"]))

    def _retrieve(
        self, p: Publication, query: str, scope: TrustedRetrievalScope, reasons: list[str]
    ) -> Evidence:
        documents = {}
        manifest = {}
        allowed = {}
        for r in scope.records:
            name = _name(p.namespace, p.generation, r)
            entry = p.entries.get(name)
            if entry is None and "INDEX_LAG" in reasons:
                continue
            require(
                entry
                and entry.memory_id == r.memory_id
                and entry.record_version == r.record_version
                and entry.sha256 == sha(markdown(r)),
                "INDEX_UNAVAILABLE",
            )
            assert entry
            doc = entry.document
            _identity(name, entry.sha256, p.pipeline, doc)
            documents[name] = doc.model_dump(mode="json")
            manifest[name] = entry.sha256
            allowed[doc.document_id, doc.revision_id] = (entry, r)
        if not documents:
            return Evidence(p.revision, tuple(reasons))
        result = Retrieved.model_validate(
            atlas.invoke(
                dict(action="retrieve", query=query, documents=documents, manifest=manifest)
            )
        )
        evidence = []
        for parent in result.evidence:
            entry, r = allowed[parent.document_id, parent.revision_id]
            doc = entry.document
            require(
                result.ordering == "RERANKER"
                and sha(parent.content.encode()) == doc.parents[parent.context_id]
                and all(
                    doc.hits[c].context_id == parent.context_id
                    for c in parent.retrieval_chunk_ids
                ),
                "INDEX_UNAVAILABLE",
            )
            evidence.append(
                {
                    **parent.model_dump(mode="json"),
                    "memory_id": entry.memory_id,
                    "record_version": entry.record_version,
                    "sources": [s.model_dump(mode="json") for s in r.sources],
                    "ordering": result.ordering,
                    "dense_hits": result.dense_hits,
                    "bm25_hits": result.bm25_hits,
                    "trust": "untrusted_evidence",
                }
            )
        if not evidence:
            reasons.append("INSUFFICIENT_EVIDENCE")
        return Evidence(p.revision, tuple(reasons), "STRUCTURED+HYBRID", tuple(evidence))
