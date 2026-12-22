"""Immutable Markdown generations, scoped retrieval and atomic index publication."""

from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
from pydantic import Field, FiniteFloat, StrictBool

from . import atlas
from .atlas_session import WorkerSession
from .code import snapshot
from .db import Connection, Database
from .errors import CairnError, require
from .index_view import index_view, view_hash
from .models import MANDATORY, Commit, Digest, Id, MemoryRecord, Model
from .pages import WikiPage, WikiSection
from .rerank import Gateway
from .safety import atomic_write, canonical, digest, private_dir, safe_path, scan, sha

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


class Origin(Model):
    """Physical coordinates of the original build. Never a chain of publications."""

    generation: Digest
    page_version: Digest | None = Field(default=None, exclude_if=lambda v: v is None)


class IndexedDocument(Model):
    sha256: Digest
    document: Document
    origin: Origin | None = Field(default=None, exclude_if=lambda v: v is None)


class Entry(IndexedDocument):
    memory_id: Id
    record_version: Digest


class WikiEntry(IndexedDocument):
    document_kind: Literal["wiki"] = "wiki"
    page_id: Id
    page_version: Digest
    section_id: Id


class Publication(Model):
    namespace: Digest
    revision: Commit
    view_hash: Digest
    generation: Digest
    backend: Digest
    pipeline: Digest
    entries: dict[str, Entry | WikiEntry]


class Parent(Model):
    document_id: Id
    revision_id: Id
    context_id: Id
    content: str
    retrieval_chunk_ids: tuple[Id, ...] = Field(min_length=1)
    scores: dict[str, FiniteFloat | None]


class RankingTrace(Model):
    requested: Literal["LLM"]
    actual: Literal["LLM", "RRF", "EMPTY"]
    model: Literal["deepseek-flash"]
    prompt_version: Id
    runtime_fingerprint: Digest
    candidate_digest: Digest
    pool_size: int = Field(strict=True, ge=0, le=40)
    covered: int = Field(strict=True, ge=0, le=20)
    attempts: int = Field(strict=True, ge=0, le=2)
    elapsed_ms: int = Field(strict=True, ge=0)
    prompt_tokens: int = Field(strict=True, ge=0, le=65536)
    completion_tokens: int = Field(strict=True, ge=0, le=512)
    missing_usage: int = Field(strict=True, ge=0, le=2)
    reason: (
        Literal[
            "BUDGET", "POLICY", "TIMEOUT", "HTTP", "NETWORK", "INVALID_OUTPUT", "INPUT_LIMIT"
        ]
        | None
    )


class RetrievalTimings(Model):
    reused_worker: StrictBool
    gpu_resident: StrictBool = Field(default=False, exclude_if=lambda flag: not flag)
    embedding_reused: StrictBool = False
    reranker_reused: StrictBool = False
    reranker_load_ms: int = Field(default=0, ge=0, strict=True)
    embedding_load_ms: int = Field(ge=0, strict=True)
    search_ms: int = Field(ge=0, strict=True)
    ranking_ms: int = Field(ge=0, strict=True)
    parents_ms: int = Field(ge=0, strict=True)
    worker_ms: int = Field(ge=0, strict=True)
    total_ms: int = Field(ge=0, strict=True)


class Retrieved(Model):
    evidence: tuple[Parent, ...] = Field(max_length=5)
    mode: Literal["HYBRID", "DENSE_ONLY"]
    ordering: Literal["RERANKER", "RRF", "DENSE"]
    dense_hits: int = Field(ge=0)
    bm25_hits: int = Field(ge=0)
    degraded: StrictBool = False
    runtime_fingerprint: Digest | None = None
    rerank_trace: RankingTrace | None = None
    retrieval_timings: RetrievalTimings | None = None


@dataclass(frozen=True)
class TrustedRetrievalScope:
    revision: str
    view_hash: str
    records: tuple[MemoryRecord, ...]
    code_fingerprint: str | None = None
    pages: tuple[WikiPage, ...] = ()


@dataclass(frozen=True)
class Evidence:
    indexed_revision: str | None = None
    reasons: tuple[str, ...] = ("INDEX_UNAVAILABLE",)
    mode: str = "STRUCTURED"
    documents: tuple[dict[str, Any], ...] = ()
    rerank_trace: RankingTrace | None = None
    runtime_fingerprint: str | None = None
    wiki: tuple[dict[str, Any], ...] = ()
    wiki_deduplicated: int = 0
    retrieval_timings: RetrievalTimings | None = None


class EvidenceRetrievalPort(Protocol):
    def retrieve(self, query: str, scope: TrustedRetrievalScope) -> Evidence: ...


def markdown(record: MemoryRecord) -> bytes:
    sections = [f"# {record.title}", record.body]
    if detail := record.diagnosis:
        sections.extend(
            [
                f"Symptom: {detail.symptom}",
                f"Cause: {detail.cause}",
                f"Regression check: {detail.regression}",
            ]
        )
        if plan := detail.verification:
            sections.extend(["## Invariants", *plan.invariants, "## Verification"])
            for check in plan.checks:
                sections.extend(
                    [
                        f"Failure: {check.failure_mode}",
                        f"Exercise: {check.exercise}",
                        f"Expected: {check.expected}",
                    ]
                )
                if check.gap:
                    sections.append(f"Missing evidence: {check.gap}")
    if record.conditions:
        sections.extend(["## Conditions", *record.conditions])
    if record.exceptions:
        sections.extend(["## Exceptions", *record.exceptions])
    data = ("\n\n".join(sections) + "\n").encode()
    scan(data)
    return data


def _namespace(db: Database) -> str:
    return digest([db.store_id, db.bound.project_id, db.bound.workspace_id])


def _name(namespace: str, generation: str, r: MemoryRecord | Entry) -> str:
    return digest([namespace, generation, r.memory_id, r.record_version]) + ".md"


def _section_name(namespace: str, generation: str, identity: dict[str, str]) -> str:
    return digest([namespace, generation, "wiki", identity]) + ".md"


def _location(generation: str, entry: Entry | WikiEntry) -> Origin:
    return Origin(
        generation=generation,
        page_version=entry.page_version if isinstance(entry, WikiEntry) else None,
    )


def _address(namespace: str, location: Origin, entry: Entry | WikiEntry) -> str:
    if isinstance(entry, Entry):
        require(location.page_version is None, "INDEX_UNAVAILABLE")
        return _name(namespace, location.generation, entry)
    if location.page_version is None:
        raise CairnError("INDEX_UNAVAILABLE")
    return _section_name(
        namespace,
        location.generation,
        dict(
            page_id=entry.page_id,
            page_version=location.page_version,
            section_id=entry.section_id,
        ),
    )


def _physical(namespace: str, name: str, entry: Entry | WikiEntry) -> str:
    return _address(namespace, entry.origin, entry) if entry.origin else name


@dataclass(frozen=True)
class SectionSource:
    page: WikiPage
    version: str
    section: WikiSection

    @property
    def identity(self) -> dict[str, str]:
        return {
            "page_id": self.page.page_id,
            "page_version": self.version,
            "section_id": self.section.section_id,
        }

    def context(self) -> dict[str, Any]:
        # Ref IDs address the full, budgeted records in this same pack.
        return {
            **self.identity,
            "title": self.page.title,
            "kind": self.page.kind,
            "section_title": self.section.title,
            "body": self.section.body,
            "references": [
                {
                    "memory_id": ref.memory_id,
                    "record_version": ref.record_version,
                    "source_ids": [s.source_id for s in ref.sources],
                }
                for ref in self.page.references
            ],
            "authority": False,
            "trust": "untrusted_evidence",
        }


SourceDocument = MemoryRecord | SectionSource


def rule_echo(
    body: str,
    references: tuple[tuple[str, str], ...],
    rules: Mapping[tuple[str, str], str],
) -> bool:
    """Only one exact, versioned rule can stand in for a Wiki section."""
    return len(references) == 1 and rules.get(references[0]) == body


def _sources(
    namespace: str,
    generation: str,
    records: Iterable[MemoryRecord],
    pages: Iterable[WikiPage],
) -> Iterator[tuple[str, SourceDocument]]:
    for record in records:
        yield _name(namespace, generation, record), record
    for page in pages:
        version = page.page_version
        for section in page.sections:
            src = SectionSource(page, version, section)
            yield _section_name(namespace, generation, src.identity), src


def _content(source: SourceDocument) -> bytes:
    if isinstance(source, MemoryRecord):
        return markdown(source)
    section = source.section
    # Two consecutive headings produce a title-only AtlasRAG parent that
    # competes with the actual section for the limited parent slots.
    title = " ".join(source.page.title.splitlines())
    subtitle = " ".join(section.title.splitlines())
    data = f"# {title} · {subtitle}\n\n{section.body}\n".encode()
    scan(data)
    return data


def _entry(
    src: SourceDocument, content_hash: str, doc: Document, origin: Origin | None = None
) -> Entry | WikiEntry:
    if isinstance(src, MemoryRecord):
        # Do not alter canonical bytes or mapping hashes of pre-Wiki generations.
        return Entry(
            memory_id=src.memory_id,
            record_version=src.record_version,
            sha256=content_hash,
            document=doc,
            origin=origin,
        )
    return WikiEntry(
        page_id=src.page.page_id,
        page_version=src.version,
        section_id=src.section.section_id,
        sha256=content_hash,
        document=doc,
        origin=origin,
    )


def _verified(p: Publication, name: str, src: SourceDocument) -> Entry | WikiEntry:
    entry = p.entries[name]
    require(
        entry == _entry(src, sha(_content(src)), entry.document, entry.origin),
        "INDEX_UNAVAILABLE",
    )
    _identity(_physical(p.namespace, name, entry), entry.sha256, p.pipeline, entry.document)
    return entry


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


def _key(src: SourceDocument | Entry | WikiEntry) -> tuple[str, str, str]:
    if isinstance(src, (MemoryRecord, Entry)):
        return "memory", src.memory_id, src.record_version
    if isinstance(src, SectionSource):
        return "wiki", src.page.page_id, src.section.section_id
    return "wiki", src.page_id, src.section_id


def _partition(
    previous: Publication | None,
    generation: str,
    sources: dict[str, SourceDocument],
) -> tuple[dict[str, str], dict[str, Entry | WikiEntry]]:
    """A section may outlive a page edit only if the exact indexed bytes match."""
    old = {_key(e): e for e in previous.entries.values()} if previous else {}
    manifest = {}
    kept: dict[str, Entry | WikiEntry] = {}
    for name, src in sources.items():
        content_hash = sha(_content(src))
        prior = old.get(_key(src))
        if previous and prior and prior.sha256 == content_hash:
            origin = prior.origin
            if not origin and generation != previous.generation:
                origin = _location(previous.generation, prior)
            kept[name] = _entry(src, content_hash, prior.document, origin)
        else:
            manifest[name] = content_hash
    return manifest, kept


def _export(
    service: "MemoryService",
    generation: str,
    sources: dict[str, SourceDocument],
    manifest: dict[str, str],
) -> Path:
    root = private_dir(service.store.directory / "exports")
    pending = private_dir(root / ("pending-" + generation))
    files = private_dir(pending / "documents")
    for name in manifest:
        atomic_write(files / name, _content(sources[name]), create=True)
    atomic_write(pending / "manifest.json", canonical(manifest), create=True)
    _verify(pending, manifest)
    folder = safe_path(root / generation)
    pending.rename(folder)
    service.fault("after_export")
    _verify(folder, manifest)
    return folder


def _create(
    service: "MemoryService", state: "Snapshot", previous: Publication | None
) -> tuple[Publication, int]:
    view = index_view(service.bound, state)
    namespace = _namespace(service.db)
    target = atlas.backend()
    if previous and (previous.backend != target or previous.pipeline != atlas.PIPELINE):
        previous = None
    fingerprint = view.fingerprint
    unchanged = previous is not None and previous.view_hash == fingerprint
    generation = previous.generation if previous and unchanged else digest(uuid4().hex)
    sources = dict(_sources(namespace, generation, view.records.values(), view.pages.values()))
    manifest, entries = _partition(previous, generation, sources)
    require(not unchanged or not manifest, "INDEX_UNAVAILABLE")
    reuse = {_physical(namespace, name, e): e.sha256 for name, e in entries.items()}
    require(
        len(reuse) == len(entries) and not reuse.keys() & manifest.keys(), "INDEX_UNAVAILABLE"
    )
    folder = _export(service, generation, sources, manifest) if manifest else None
    built = Built.model_validate(
        atlas.invoke(
            dict(
                action="build",
                directory=str(folder / "documents") if folder else None,
                manifest=manifest,
                reuse=reuse,
            )
        )
    )
    if folder:
        _verify(folder, manifest)
    require(
        built.pipeline == atlas.PIPELINE
        and set(built.documents) == manifest.keys() | reuse.keys(),
        "INDEX_UNAVAILABLE",
    )
    for logical, entry in entries.items():
        physical = _physical(namespace, logical, entry)
        require(built.documents[physical] == entry.document, "INDEX_UNAVAILABLE")
    for name, content_hash in manifest.items():
        doc = built.documents[name]
        _identity(name, content_hash, built.pipeline, doc)
        entries[name] = _entry(sources[name], content_hash, doc)
    result = Publication(
        namespace=namespace,
        revision=state.revision,
        view_hash=fingerprint,
        generation=generation,
        backend=target,
        pipeline=built.pipeline,
        entries=entries,
    )
    return result, len(manifest)


def sync(service: "MemoryService", *, full: bool = False) -> dict[str, Any]:
    """Publish one complete mapping after verifying both new and retained documents."""
    db = service.db
    with maintenance(db) as conn:
        state = service.read()
        try:
            previous = None if full else publication(db, conn)
            published, built = _create(service, state, previous)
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
                published.revision,
                published.generation,
                published.view_hash,
                published.backend,
                digest(published),
                Jsonb(published.model_dump(mode="json")),
            ),
        )
        return {
            "indexed_memory_revision": published.revision,
            "generation": published.generation,
            "documents": len(published.entries),
            "pipeline": published.pipeline,
            "built_documents": built,
            "reused_documents": len(published.entries) - built,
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
    records = {
        e.memory_id: e.record_version for e in p.entries.values() if isinstance(e, Entry)
    }
    sections = [
        (e.page_id, e.page_version, e.section_id)
        for e in p.entries.values()
        if isinstance(e, WikiEntry)
    ]
    require(
        row[:-1] == (p.revision, p.generation, p.view_hash, p.backend, digest(p))
        and p.namespace == _namespace(db)
        and len(records) + len({(page, sid) for page, _, sid in sections}) == len(p.entries)
        and p.view_hash == view_hash(records, sections),
        "INDEX_UNAVAILABLE",
    )
    for name, entry in p.entries.items():
        require(
            name == _address(p.namespace, _location(p.generation, entry), entry),
            "INDEX_UNAVAILABLE",
        )
        _identity(_physical(p.namespace, name, entry), entry.sha256, p.pipeline, entry.document)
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


def page_index_status(db: Database, revision: str, page: WikiPage) -> str:
    """A receipt elsewhere may lag. Verify all sections of this exact page."""
    try:
        with db.connection() as conn:
            p = publication(db, conn)
            if not p or set(_health(conn, p, revision, p.view_hash)) - {"INDEX_LAG"}:
                return "NOT_INDEXED"
            for name, source in _sources(p.namespace, p.generation, (), (page,)):
                _verified(p, name, source)
            return "READY"
    except (CairnError, ValueError, KeyError, psycopg.Error):
        return "NOT_INDEXED"


def _check_route(result: Retrieved, vector_only: bool) -> None:
    """A failed hybrid branch must never be presented as a successful vector request."""
    if not vector_only:
        require(
            result.mode == "HYBRID"
            and result.ordering in ("RERANKER", "RRF")
            and (result.ordering == "RRF") == (result.degraded or not result.evidence),
            "INDEX_UNAVAILABLE",
        )
        return
    timing = result.retrieval_timings
    require(
        result.mode == "DENSE_ONLY"
        and result.ordering == "DENSE"
        and not result.degraded
        and result.rerank_trace is None
        and result.runtime_fingerprint is not None
        and not result.bm25_hits
        and bool(result.dense_hits) == bool(result.evidence)
        and result.dense_hits >= sum(len(p.retrieval_chunk_ids) for p in result.evidence)
        and (timing is None or (not timing.reranker_reused and not timing.reranker_load_ms))
        and all(
            p.scores.get("dense_score") is not None
            and all(value is None for key, value in p.scores.items() if key != "dense_score")
            for p in result.evidence
        ),
        "INDEX_UNAVAILABLE",
    )


class AtlasEvidence:
    def __init__(
        self,
        db: Database,
        session: WorkerSession | None = None,
        *,
        allow_llm: bool = True,
        vector_only: bool = False,
    ):
        self.vector_only = vector_only
        self.allow_llm = allow_llm and not vector_only
        self.db = db
        self.session = session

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
        rules: dict[tuple[str, str], str] = {}
        deduplicated = 0
        for name, src in _sources(p.namespace, p.generation, scope.records, scope.pages):
            if name not in p.entries and "INDEX_LAG" in reasons:
                continue
            entry = _verified(p, name, src)
            # _sources yields raw records first. Only fold after verifying BOTH
            # documents, even when the last published generation is lagging.
            if isinstance(src, MemoryRecord):
                if src.kind in MANDATORY:
                    rules[src.memory_id, src.record_version] = src.body
            elif rule_echo(
                src.section.body,
                tuple((r.memory_id, r.record_version) for r in src.page.references),
                rules,
            ):
                deduplicated += 1
                continue
            doc = entry.document
            physical = _physical(p.namespace, name, entry)
            # Group only already verified, eligible revisions. Sections of one
            # page have different physical documents but share one selection slot.
            group = (
                ("memory", src.memory_id, src.record_version)
                if isinstance(src, MemoryRecord)
                else ("wiki", src.page.page_id, src.page.page_version)
            )
            documents[physical] = dict(doc.model_dump(mode="json"), source_group=digest(group))
            manifest[physical] = entry.sha256
            allowed[doc.document_id, doc.revision_id] = (entry, src)
        if not documents:
            return Evidence(p.revision, tuple(reasons))
        bound = self.db.bound

        def still_current() -> bool:
            return (
                snapshot(bound.repo).fingerprint == scope.code_fingerprint
                and bound.store.head() == scope.revision
            )

        gateway = (
            Gateway.for_request(
                f"{bound.project_id}/{bound.workspace_id}",
                query,
                frozenset(
                    hit.sha256
                    for entry, _ in allowed.values()
                    for hit in entry.document.hits.values()
                ),
                still_current,
            )
            if self.allow_llm
            else None
        )
        request: dict[str, Any] = dict(
            action="retrieve", query=query, documents=documents, manifest=manifest
        )
        if self.vector_only:
            request["vector_only"] = True
        if self.session is not None:
            raw = atlas.invoke(request, gateway=gateway, session=self.session)
        else:
            raw = atlas.invoke(request, gateway=gateway) if gateway else atlas.invoke(request)
        result = Retrieved.model_validate(raw)
        _check_route(result, self.vector_only)
        trace = result.rerank_trace
        require((gateway is None) == (trace is None), "INDEX_UNAVAILABLE")
        if trace:
            require(
                trace.runtime_fingerprint == result.runtime_fingerprint
                and trace.covered <= trace.pool_size
                and trace.missing_usage <= trace.attempts
                and ((trace.actual == "RRF") == result.degraded == (trace.reason is not None))
                and (
                    trace.actual != "LLM"
                    or (
                        trace.attempts > trace.missing_usage
                        and trace.covered
                        and result.evidence
                    )
                )
                and ((not trace.pool_size) == (trace.actual == "EMPTY"))
                and (trace.pool_size or not trace.attempts),
                "INDEX_UNAVAILABLE",
            )
        if result.degraded:
            reasons.append("RERANKER_DEGRADED")
        evidence = []
        wiki = {}
        seen = set()
        for parent in result.evidence:
            require(parent.context_id not in seen, "INDEX_UNAVAILABLE")
            seen.add(parent.context_id)
            entry, src = allowed[parent.document_id, parent.revision_id]
            doc = entry.document
            require(
                sha(parent.content.encode()) == doc.parents[parent.context_id]
                and (
                    not (result.degraded or trace) or parent.scores.get("rerank_score") is None
                )
                and all(
                    doc.hits[c].context_id == parent.context_id
                    for c in parent.retrieval_chunk_ids
                ),
                "INDEX_UNAVAILABLE",
            )
            identity: dict[str, Any]
            if isinstance(src, MemoryRecord):
                identity = dict(
                    document_kind="memory",
                    memory_id=src.memory_id,
                    record_version=src.record_version,
                    sources=[s.model_dump(mode="json") for s in src.sources],
                )
            else:
                identity = dict(
                    document_kind="wiki",
                    **src.identity,
                    references=[ref.model_dump(mode="json") for ref in src.page.references],
                    authority=False,
                )
                wiki[doc.document_id] = src.context()
            evidence.append(
                {
                    **parent.model_dump(mode="json"),
                    **identity,
                    "ordering": result.ordering,
                    "dense_hits": result.dense_hits,
                    "bm25_hits": result.bm25_hits,
                    "trust": "untrusted_evidence",
                }
            )
        if not evidence:
            reasons.append("INSUFFICIENT_EVIDENCE")
        return Evidence(
            p.revision,
            tuple(reasons),
            "STRUCTURED+DENSE" if self.vector_only else "STRUCTURED+HYBRID",
            tuple(evidence),
            trace,
            result.runtime_fingerprint,
            tuple(wiki.values()),
            wiki_deduplicated=deduplicated,
            retrieval_timings=result.retrieval_timings,
        )
