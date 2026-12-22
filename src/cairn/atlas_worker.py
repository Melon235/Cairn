"""Private local bridge, executed by the pinned AtlasRAG interpreter.

Only the service creates wire requests. No HTTP generation, Web, Redis, session,
or query rewriting applications are constructed.
"""

import asyncio
import gc
import hashlib
import json
import os
import socket
import sys
import time
from collections.abc import Iterator
from contextlib import ExitStack, aclosing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

Payload = dict[str, Any]


def check(valid: object) -> None:
    if not valid:
        raise ValueError("AtlasRAG evidence could not be verified")


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _elapsed(start: float) -> int:
    return int((time.monotonic() - start) * 1000)


def _offline(event: str, args: tuple[Any, ...]) -> None:
    # Only the parent can send an authorized ranking request. The worker
    # and all embedding/ingestion paths retain the loopback-only policy.
    if event == "socket.connect" and isinstance(args[1], tuple):
        check(args[1][0] in ("127.0.0.1", "::1"))


def config(directory: Path, *, vector_only: bool = False) -> Any:
    from atlasrag.config.models import RuntimeConfig
    from atlasrag.providers.embedding.qwen import QWEN_DIMENSION, QWEN_MODEL_ID, QWEN_REVISION
    from atlasrag.services.ingestion.chunking import DEFAULT_CHUNKER_BEHAVIOR_VERSION

    reranker_id = reranker_revision = "disabled"
    if not vector_only:
        from atlasrag.providers.reranker.bge import BGE_RERANKER_MODEL_ID, BGE_RERANKER_REVISION

        reranker_id, reranker_revision = BGE_RERANKER_MODEL_ID, BGE_RERANKER_REVISION

    pg = urlsplit(os.environ["CAIRN_ATLAS_DSN"])
    mv = urlsplit(os.environ["CAIRN_MILVUS_URI"])
    # Required, unused fields in the frozen QA config have inert values.
    return RuntimeConfig.model_validate(
        {
            "infrastructure": dict(
                knowledge_directory=str(directory),
                postgres_host=pg.hostname,
                postgres_port=pg.port or 5432,
                postgres_database=pg.path[1:],
                postgres_user=pg.username,
                postgres_password="unused",
                redis_host="127.0.0.1",
                redis_port=1,
                milvus_host=mv.hostname,
                milvus_port=mv.port,
                searxng_url="http://127.0.0.1:1",
            ),
            "models": dict(
                embedding_model_id=QWEN_MODEL_ID,
                embedding_model_revision=QWEN_REVISION,
                embedding_tokenizer_id=QWEN_MODEL_ID,
                embedding_tokenizer_revision=QWEN_REVISION,
                reranker_model_id=reranker_id,
                reranker_model_revision=reranker_revision,
                query_model_id="disabled",
                query_model_revision="disabled",
                generation_model_id="disabled",
                generation_model_revision="disabled",
                deepseek_api_key="disabled",
                model_device="cuda:0",
            ),
            "part_i": dict(
                loader_behavior_version="loader-v1",
                parser_behavior_version="parser-v1",
                chunker_behavior_version=DEFAULT_CHUNKER_BEHAVIOR_VERSION,
                representation_version="representation-v1",
                embedding_dimension=QWEN_DIMENSION,
                bm25_analyzer="standard",
                milvus_schema_version="schema-v1",
                milvus_index_version="index-v1",
            ),
            "retrieval": dict(
                query_construction_version="verbatim",
                retrieval_semantics_version="local-dense-v1"
                if vector_only
                else "local-v2-source-rounds",
                sufficiency_strategy="disabled",
                sufficiency_version="disabled",
                reranker_strategy="disabled" if vector_only else "bge",
            ),
            "answer": dict(
                generation_prompt_version="disabled",
                web_evidence_strategy="disabled",
                compression_strategy="disabled",
                citation_policy_version="disabled",
                output_policy_version="disabled",
            ),
            "cache": dict(
                query_cache_enabled=False,
                parent_cache_enabled=False,
                query_ttl_seconds=1,
                parent_ttl_seconds=1,
            ),
            "maintenance": dict(
                max_document_concurrency=1,
                drain_timeout_seconds=30,
                shutdown_timeout_seconds=30,
            ),
            "observability": dict(
                trace_sample_rate=0.0, log_level="ERROR", log_directory=".", log_queries=False
            ),
            "runtime": dict(postgres_pool_min_size=1, postgres_pool_max_size=6),
        }
    )


class OnlyMarkdown:
    async def parse(self, source: Any, context: Any) -> None:
        raise ValueError("unsupported export type")


async def _build_changes(
    request: Payload, pool: Any, factory: Any, index: Any, runtime: Any, pipeline: str
) -> None:
    from atlasrag.application.document_build import DocumentBuildRunner
    from atlasrag.domain.ingestion.source import derive_document_id, derive_revision_id
    from atlasrag.graphs.indexing.contracts import BuildRequest
    from atlasrag.providers.embedding.qwen import QwenEmbeddingProvider
    from atlasrag.providers.parsing.markdown import MarkdownParser
    from atlasrag.providers.parsing.routing import ParserRouter
    from atlasrag.repositories.postgres.locks import PostgresAdvisoryLockManager
    from atlasrag.repositories.postgres.runtime_metadata import RuntimeMetadataRepository
    from atlasrag.services.indexing.build import BuildResources
    from atlasrag.services.sync.scanner import KnowledgeDirectoryScanner

    folder = Path(request["directory"])
    scanned = KnowledgeDirectoryScanner().scan(folder)
    check(
        {e.source.relative_source_path: e.content_hash for e in scanned.entries}
        == request["manifest"]
    )
    embedding = QwenEmbeddingProvider(device="cuda:0")
    await embedding.initialize(allow_download=False)
    deny = OnlyMarkdown()
    resources = BuildResources(
        config=runtime,
        uow_factory=factory,
        embedding=embedding,
        index=index,
        clock=lambda: datetime.now(UTC),
        parsers=ParserRouter(markdown=MarkdownParser(), mineru=deny, docling=deny, text=deny),
    )
    runner = DocumentBuildRunner(
        resources=resources,
        pool=pool,
        lock_manager_factory=PostgresAdvisoryLockManager,
        metadata_repository_factory=RuntimeMetadataRepository,
        max_concurrent_builds=1,
        pool_capacity=6,
    )
    for entry in scanned.entries:
        path = entry.source.relative_source_path
        check(path.endswith(".md"))
        did = derive_document_id(path)
        rid = derive_revision_id(did, entry.content_hash, pipeline)
        result = await runner.build(
            BuildRequest(source=entry.source, expected_pipeline_fingerprint=pipeline)
        )
        check(
            result.outcome == "READY" and (result.document_id, result.revision_id) == (did, rid)
        )


async def _verified_hits(
    index: Any, did: str, rid: str, expected: dict[str, str]
) -> dict[str, dict[str, str]]:
    """Match all non-vector fields, including the text used by BM25."""
    hits = {}
    async with aclosing(index.iter_revision_projection(did, rid)) as rows:
        async for row in rows:
            observed = json.dumps(
                row.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            )
            check(row.chunk_id not in hits and expected.get(row.chunk_id) == observed)
            hits[row.chunk_id] = {
                "context_id": row.parent_id or row.chunk_id,
                "sha256": _hash(row.content),
            }
    check(hits and hits.keys() == expected.keys())
    return hits


async def build(request: Payload, pool: Any, factory: Any, index: Any) -> Payload:
    from atlasrag.config.fingerprint import pipeline_fingerprint
    from atlasrag.domain.ingestion.source import derive_document_id, derive_revision_id
    from atlasrag.domain.ingestion.validation import ValidationOutcome
    from atlasrag.services.ingestion.mapping import (
        map_chunks_from_stored,
        map_current_document_from_stored,
    )
    from atlasrag.services.ingestion.validation import validate_chunk_set
    from atlasrag.services.sync.verification import expected_current_projection

    changes = request["manifest"]
    reuse = request["reuse"]
    check(not changes.keys() & reuse.keys())
    runtime = config(Path(request["directory"]) if changes else Path.cwd())
    pipeline = pipeline_fingerprint(runtime)
    if changes:
        await _build_changes(request, pool, factory, index, runtime, pipeline)

    # Re-read both stores. No cached hits or parents from Cairn are supplied.
    documents = {}
    for path, content_hash in (changes | reuse).items():
        did = derive_document_id(path)
        rid = derive_revision_id(did, content_hash, pipeline)
        async with factory() as unit:
            document = await unit.documents.get_by_id(did)
            check(
                document is not None
                and document.relative_source_path == path
                and document.current_revision_id == rid
                and document.current_content_hash == content_hash
                and document.current_pipeline_fingerprint == pipeline
            )
            elements = await unit.elements.list_for_revision(did, rid)
            chunks = await unit.chunks.list_for_revision(did, rid)
        current = map_current_document_from_stored(document, elements, revision_id=rid)
        canonical = map_chunks_from_stored(chunks)
        check(validate_chunk_set(current, canonical).outcome is not ValidationOutcome.FAIL)
        expected = expected_current_projection(
            current, canonical, representation_version=runtime.part_i.representation_version
        )
        parents = {c.chunk_id: _hash(c.content) for c in chunks if c.parent_id is None}
        hits = await _verified_hits(index, did, rid, expected)
        check(all(hit["context_id"] in parents for hit in hits.values()))
        documents[path] = {
            "document_id": did,
            "revision_id": rid,
            "hits": hits,
            "parents": parents,
        }
    return {"pipeline": pipeline, "documents": documents}


class _Resident(dict[str, Any]):
    """Local providers bound to one live, dedicated advisory lock owner."""

    def __init__(self, lease: Any) -> None:
        super().__init__()
        self.lease = lease


async def _activate(kind: str, factory: Any, parked: Payload | None) -> tuple[Any, bool]:
    """Only the private, serial local worker can opt in to reusing weights."""
    if parked is not None and kind in parked:
        provider = parked.pop(kind)
        # The pinned providers expose no relocation API. Move the initialized
        # model only, keeping its exact dtype and configured execution device.
        loaded = provider._loaded
        check(str(loaded.identity.device) == "cuda:0")
        if not isinstance(parked, _Resident):
            loaded.model.to(loaded.identity.device)
        check(all(str(p.device) == "cuda:0" for p in loaded.model.parameters()))
        return provider, True
    provider = factory(device="cuda:0")
    await provider.initialize(allow_download=False)
    return provider, False


def _park(kind: str, provider: Any, parked: Payload | None) -> None:
    if parked is not None:
        loaded = provider._loaded
        device = "cuda:0" if isinstance(parked, _Resident) else "cpu"
        if device == "cpu":
            loaded.model.to(device)
        check(all(str(p.device) == device for p in loaded.model.parameters()))
        check(all(str(b.device) == device for b in loaded.model.buffers()))
        parked[kind] = provider


async def _retrieve_pool(
    query: str, embedding: Any, index: Any, profile: Any, snapshot: Any, vector_only: bool
) -> tuple[Any, Any]:
    from atlasrag.domain.requests import LocalRetrievalRequest
    from atlasrag.services.local_evidence.retrieval import DenseRetriever
    from atlasrag.services.local_evidence.scope import (
        RetrievalFilterCompiler,
        RetrievalScopeBuilder,
    )

    req = LocalRetrievalRequest(original_query=query, retrieval_query=query)
    builder = RetrievalScopeBuilder()
    compiler = RetrievalFilterCompiler()
    dense = DenseRetriever(embedding=embedding, search=index, profile=profile)
    if vector_only:
        from atlasrag.domain.retrieval import CandidatePool

        # Resolve exactly the same authorized publication as the hybrid service.
        # A deliberate dense request is independent of sparse branch availability.
        scope = builder.build(req)
        published = await snapshot.load()
        compiled = compiler.compile(scope, published)
        check(not compiled.empty)
        result = await dense.retrieve(
            req.retrieval_query, filter_expression=compiled.expression, published=published
        )
        check(result.branch == "DENSE" and result.status in ("OK", "EMPTY"))
        return CandidatePool(
            candidates=result.candidates,
            retrieval_mode="DENSE_ONLY",
            ordering="DENSE",
            degraded=False,
        ), None

    from atlasrag.services.local_evidence.fusion import fuse
    from atlasrag.services.local_evidence.retrieval import BM25Retriever, HybridRetrievalService

    branches = await HybridRetrievalService(
        scope_builder=builder,
        snapshot=snapshot,
        compiler=compiler,
        dense=dense,
        bm25=BM25Retriever(search=index, profile=profile),
    ).retrieve(req)
    pool = fuse(branches.dense, branches.bm25, profile=profile)
    check(not pool.degraded and pool.retrieval_mode == "HYBRID")
    return pool, branches


async def search(request: Payload, factory: Any, index: Any) -> Payload:
    from atlasrag.config.fingerprint import pipeline_fingerprint
    from atlasrag.domain.ingestion.source import derive_document_id, derive_revision_id
    from atlasrag.providers.embedding.qwen import QwenEmbeddingProvider
    from atlasrag.services.local_evidence.profile import LocalEvidenceProfile
    from atlasrag.services.local_evidence.scope import (
        PublishedRevisionSet,
        PublishedRevisionSnapshotService,
    )

    docs = request["documents"]
    vector_only = request.get("vector_only", False)
    check(isinstance(vector_only, bool))
    if vector_only:
        check("rerank" not in request and "reranker" not in request.get("_parked", {}))
    pipeline = pipeline_fingerprint(config(Path.cwd(), vector_only=vector_only))
    pairs = {}
    for name, value in docs.items():
        did = derive_document_id(name)
        rid = derive_revision_id(did, request["manifest"][name], pipeline)
        check((did, rid) == (value["document_id"], value["revision_id"]))
        pairs[did, rid] = value
    check(pairs and len(pairs) == len(docs))

    class ScopedSnapshot:
        async def load(self) -> Any:
            current = await PublishedRevisionSnapshotService(factory).load()
            subset = PublishedRevisionSet(
                revisions=tuple(
                    rev
                    for rev in current.revisions
                    if (rev.document_id, rev.revision_id) in pairs
                )
            )
            check(set(subset.pairs) == set(pairs))
            return subset

    start = time.monotonic()
    parked = request.get("_parked")
    embedding, reused = await _activate("embedding", QwenEmbeddingProvider, parked)
    loaded = _elapsed(start)
    start = time.monotonic()
    profile = LocalEvidenceProfile()
    query = request["query"]
    fused, branches = await _retrieve_pool(
        query, embedding, index, profile, ScopedSnapshot(), vector_only
    )
    for candidate in fused.candidates:
        doc = pairs[candidate.document_id, candidate.revision_id]
        hit = doc["hits"][candidate.chunk_id]
        check(
            hit["context_id"] == (candidate.parent_id or candidate.chunk_id)
            and hit["sha256"] == _hash(candidate.retrieval_text)
        )
    # By default release embedding weights before loading BGE.
    _park("embedding", embedding, parked)
    del embedding
    if not isinstance(parked, _Resident):
        _release()
    timings: Payload = dict(
        embedding_load_ms=loaded, embedding_reused=reused, search_ms=_elapsed(start)
    )
    result = await expand(
        query, factory, profile, branches, fused, pairs, request.get("rerank"), timings, parked
    )
    if request.get("measure"):
        result["retrieval_timings"] = timings
    return result


async def listwise(
    query: str, fused: Any, profile: Any, runtime: Any, spec: Payload
) -> tuple[Any, Payload]:
    from atlasrag.config.fingerprint import runtime_fingerprint
    from atlasrag.providers.reranker.listwise import ListwiseReranker, TransportFailure
    from atlasrag.services.local_evidence.reranking import ListwiseRerankerService

    # Each packet is one whole message. Discard late responses after a timeout.
    with socket.fromfd(spec["fd"], socket.AF_UNIX, socket.SOCK_SEQPACKET) as channel:
        channel.setblocking(False)
        sequence = 0

        async def send(body: bytes) -> bytes:
            nonlocal sequence
            loop = asyncio.get_running_loop()
            tag = bytes([sequence])
            sequence += 1
            await loop.sock_sendall(channel, tag + body)
            while True:
                packet = await loop.sock_recv(channel, 65542)
                if not packet:
                    raise TransportFailure("NETWORK")
                if packet[:1] == tag:
                    if packet[1:4] == b"OK ":
                        return packet[4:]
                    raise TransportFailure(packet[1:].decode("ascii"))

        service = ListwiseRerankerService(
            provider=ListwiseReranker(
                spec["model"],
                send,
                max_attempts=spec["max_attempts"],
                timeout_seconds=spec["timeout"],
            ),
            profile=profile,
        )
        runtime = runtime.model_copy(
            update={
                "models": runtime.models.model_copy(
                    update={
                        "reranker_model_id": spec["model"],
                        "reranker_model_revision": service.behavior,
                    }
                ),
                "retrieval": runtime.retrieval.model_copy(
                    update={"reranker_strategy": "listwise"}
                ),
            }
        )
        result = await service.rank_with_trace(fused, original_query=query)
    info = result.permutation
    return result.pool, {
        "requested": "LLM",
        "actual": "RRF" if info.reason else ("LLM" if fused.candidates else "EMPTY"),
        "model": spec["model"],
        "prompt_version": result.prompt_version,
        "runtime_fingerprint": runtime_fingerprint(runtime),
        "candidate_digest": result.candidate_digest,
        "pool_size": len(fused.candidates),
        "covered": info.covered,
        "attempts": info.attempts,
        "elapsed_ms": result.elapsed_ms,
        "prompt_tokens": info.prompt_tokens,
        "completion_tokens": info.completion_tokens,
        "missing_usage": info.missing_usage,
        "reason": info.reason,
    }


def _source_rounds(
    refs: tuple[Any, ...],
    covered: tuple[Any, ...],
    pairs: dict[tuple[str, str], Any],
    limit: int,
) -> tuple[Any, ...]:
    """Take one distinct parent per source per round within the reranked prefix.

    Refs already collapse hits on the same parent. Keep the original pool for
    lineage, and never promote an unscored RRF tail over a reranked parent.
    """
    prefix = {(c.document_id, c.revision_id, c.parent_id or c.chunk_id) for c in covered}
    rounds: list[list[Any]] = []
    counts: dict[str, int] = {}
    for ref in refs:
        pair = (ref.document_id, ref.revision_id)
        if (*pair, ref.context_id) not in prefix:
            break
        group = pairs[pair]["source_group"]
        turn = counts.get(group, 0)
        if turn == len(rounds):
            rounds.append([])
        rounds[turn].append(ref)
        counts[group] = turn + 1
    heads = tuple(ref for layer in rounds for ref in layer)
    return (heads + refs[len(heads) :])[:limit]


async def expand(
    query: str,
    factory: Any,
    profile: Any,
    branches: Any,
    fused: Any,
    pairs: dict[tuple[str, str], Any],
    spec: Payload | None,
    timings: Payload,
    parked: Payload | None = None,
) -> Payload:
    from atlasrag.config.fingerprint import runtime_fingerprint
    from atlasrag.services.local_evidence.parent_context import ParentContextService
    from atlasrag.services.local_evidence.selection import UniqueEvidenceSelector

    start = time.monotonic()
    vector_only = branches is None
    runtime = config(Path.cwd(), vector_only=vector_only)
    trace = None
    if vector_only:
        check(
            spec is None
            and not fused.degraded
            and fused.retrieval_mode == "DENSE_ONLY"
            and fused.ordering == "DENSE"
        )
        ranked = fused
    elif spec is not None:
        ranked, trace = await listwise(query, fused, profile, runtime, spec)
    elif not fused.candidates:
        ranked = fused
    else:
        from atlasrag.providers.reranker.base import RerankerUnavailableError
        from atlasrag.providers.reranker.bge import BgeRerankerProvider
        from atlasrag.services.local_evidence.reranking import RerankerService

        try:
            reranker, reused = await _activate("reranker", BgeRerankerProvider, parked)
        except (RuntimeError, OSError, RerankerUnavailableError):
            ranked = fused.model_copy(update={"degraded": True})
        else:
            timings.update(reranker_reused=reused, reranker_load_ms=_elapsed(start))
            ranked = await RerankerService(provider=reranker, profile=profile).rerank(
                fused, original_query=query
            )
            if not ranked.degraded:
                _park("reranker", reranker, parked)
    check(
        vector_only
        or (ranked.degraded and ranked.ordering == "RRF")
        or (not ranked.degraded and (not ranked.candidates or ranked.ordering == "RERANKER"))
    )
    timings["ranking_ms"] = _elapsed(start)
    start = time.monotonic()
    # Ask the pinned selector for *all* unique parents before applying the
    # evidence cap. The retrieval pool is itself bounded by the two branches.
    all_parents = profile.model_copy(update={"max_evidence": max(1, len(ranked.candidates))})
    refs = UniqueEvidenceSelector(profile=all_parents).select(ranked)
    covered = (
        0 if ranked.degraded else trace["covered"] if trace else profile.max_rerank_candidates
    )
    if vector_only:
        covered = len(ranked.candidates)
    refs = _source_rounds(refs, ranked.candidates[:covered], pairs, profile.max_evidence)
    contexts = await ParentContextService(factory).expand(refs)
    check(len(contexts) == len(refs))
    evidence = []
    for parent in contexts:
        doc = pairs[parent.document_id, parent.revision_id]
        check(_hash(parent.content) == doc["parents"][parent.context_id])
        children = [
            c
            for c in ranked.candidates
            if (c.document_id, c.revision_id, c.parent_id or c.chunk_id)
            == (parent.document_id, parent.revision_id, parent.context_id)
        ]
        check(children)
        evidence.append(
            dict(
                document_id=parent.document_id,
                revision_id=parent.revision_id,
                context_id=parent.context_id,
                content=parent.content,
                retrieval_chunk_ids=[c.chunk_id for c in children],
                scores=children[0].scores.model_dump(mode="json"),
            )
        )
    timings["parents_ms"] = _elapsed(start)
    return dict(
        evidence=evidence,
        mode=ranked.retrieval_mode.value,
        ordering=ranked.ordering.value,
        degraded=ranked.degraded,
        runtime_fingerprint=trace["runtime_fingerprint"]
        if trace
        else runtime_fingerprint(runtime),
        rerank_trace=trace,
        dense_hits=len(ranked.candidates) if vector_only else len(branches.dense.candidates),
        bm25_hits=0 if vector_only else len(branches.bm25.candidates),
    )


async def run(request: Payload) -> Payload:
    from atlasrag.providers.index.milvus import MilvusIndexProvider
    from atlasrag.repositories.postgres.pool import PostgresPool
    from atlasrag.repositories.postgres.uow import PostgresUnitOfWork
    from pymilvus import MilvusClient

    pool = PostgresPool(os.environ["CAIRN_ATLAS_DSN"], min_size=1, max_size=6, timeout=5.0)
    await pool.open()
    try:

        def factory() -> Any:
            return PostgresUnitOfWork(pool)

        collection = os.environ["CAIRN_MILVUS_COLLECTION"]
        client = MilvusClient(uri=os.environ["CAIRN_MILVUS_URI"], timeout=8.0)
        index = MilvusIndexProvider(
            client, embedding_dimension=1024, collection_name=collection, timeout_seconds=20
        )
        try:
            if request["action"] == "build":
                if request["reuse"] and not request["manifest"]:
                    await index.health()
                else:
                    await index.initialize()
                return await build(request, pool, factory, index)
            check(
                request["action"] == "retrieve"
                and client.has_collection(collection_name=collection)
            )
            await index.health()
            return await search(request, factory, index)
        finally:
            await index.close()
    finally:
        await pool.close()


def _release() -> None:
    import torch

    gc.collect()
    torch.cuda.empty_cache()


@contextmanager
def _lease() -> Iterator[Any]:
    import psycopg

    # The child owns this lease even if its caller is killed. One operation at
    # a time per dedicated AtlasRAG database also bounds local GPU residency.
    with psycopg.connect(
        os.environ["CAIRN_ATLAS_DSN"], autocommit=True, connect_timeout=4
    ) as conn:
        locked = conn.execute("SELECT pg_try_advisory_lock(293922185)").fetchone()
        check(locked and locked[0])
        yield conn


def _execute(request: Payload, *, reused: bool = False, persistent: bool = False) -> Payload:
    start = time.monotonic()
    parked = request.get("_parked")
    if isinstance(parked, _Resident):
        # Never shift weights into a new lease after a connection failure.
        check(parked.lease.execute("SELECT 1").fetchone() == (1,))
        result = asyncio.run(run(request))
        result["retrieval_timings"]["gpu_resident"] = True
    else:
        with _lease():
            result = asyncio.run(run(request))
            if persistent:
                _release()
    if request.get("measure"):
        result["retrieval_timings"].update(worker_ms=_elapsed(start), reused_worker=reused)
    return result


def _exchange(fds: list[int], reused: bool, parked: Payload) -> None:
    with ExitStack() as stack:
        for fd in fds:
            os.set_inheritable(fd, False)
            stack.callback(os.close, fd)
        channel = stack.enter_context(socket.fromfd(fds[0], socket.AF_UNIX, socket.SOCK_STREAM))
        channel.settimeout(180)
        with channel.makefile("rb") as src:
            request = json.load(src)
        check(request["action"] == "retrieve" and "_parked" not in request)
        if isinstance(parked, _Resident):
            check(request.get("keep_models") is True and request.get("measure") is True)
        if request.pop("keep_models", False):
            check("rerank" not in request)
            request["_parked"] = parked
        else:
            parked.clear()
        if "rerank" in request:
            check(len(fds) == 2)
            request["rerank"]["fd"] = fds[1]
        else:
            check(len(fds) == 1)
        result = _execute(request, reused=reused, persistent=True)
        channel.sendall(json.dumps(result, ensure_ascii=False, allow_nan=False).encode())


def _session(control: socket.socket, *, resident: bool = False) -> None:
    with ExitStack() as owner:
        parked: Payload = _Resident(owner.enter_context(_lease())) if resident else {}
        try:
            _serve(control, parked)
        finally:
            if resident:
                parked.clear()
                if "torch" in sys.modules:
                    _release()


def _serve(control: socket.socket, parked: Payload) -> None:
    control.settimeout(75)
    reused = False
    while True:
        try:
            message, fds, flags, _ = socket.recv_fds(control, 1, 2)
        except TimeoutError:
            return
        if not message:
            return
        check(message == b"Q" and not flags & (socket.MSG_CTRUNC | socket.MSG_TRUNC) and fds)
        _exchange(fds, reused, parked)
        reused = True


def main() -> None:
    sys.addaudithook(_offline)
    source = Path(os.environ["CAIRN_ATLAS_ROOT"]) / "src"
    sys.path.insert(0, str(source))
    import atlasrag

    check(Path(atlasrag.__file__).resolve().parent == source / "atlasrag")
    if len(sys.argv) == 3 and sys.argv[1] in ("--session", "--gpu-session"):
        with socket.socket(fileno=int(sys.argv[2])) as control:
            _session(control, resident=sys.argv[1] == "--gpu-session")
    else:
        print(json.dumps(_execute(json.load(sys.stdin)), ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
