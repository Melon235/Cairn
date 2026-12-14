"""Private single-request bridge, executed by the pinned AtlasRAG interpreter.

Only the service creates wire requests. No HTTP generation, Web, Redis, session,
or query rewriting applications are constructed.
"""

import asyncio
import gc
import hashlib
import json
import os
import sys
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


def _offline(event: str, args: tuple[Any, ...]) -> None:
    # No prompt or document ever goes to an Internet service. Native Milvus
    # and libpq endpoints are separately restricted by the parent service.
    if event == "socket.connect" and isinstance(args[1], tuple):
        check(args[1][0] in ("127.0.0.1", "::1"))


def config(directory: Path) -> Any:
    from atlasrag.config.models import RuntimeConfig
    from atlasrag.providers.embedding.qwen import QWEN_DIMENSION, QWEN_MODEL_ID, QWEN_REVISION
    from atlasrag.providers.reranker.bge import BGE_RERANKER_MODEL_ID, BGE_RERANKER_REVISION
    from atlasrag.services.ingestion.chunking import DEFAULT_CHUNKER_BEHAVIOR_VERSION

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
                reranker_model_id=BGE_RERANKER_MODEL_ID,
                reranker_model_revision=BGE_RERANKER_REVISION,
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
                retrieval_semantics_version="local-v1",
                sufficiency_strategy="disabled",
                sufficiency_version="disabled",
                reranker_strategy="bge",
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


async def build(request: Payload, pool: Any, factory: Any, index: Any) -> Payload:
    from atlasrag.application.document_build import DocumentBuildRunner
    from atlasrag.config.fingerprint import pipeline_fingerprint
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
    runtime = config(folder)
    pipeline = pipeline_fingerprint(runtime)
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
    documents = {}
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
        async with factory() as unit:
            document = await unit.documents.get_by_id(did)
            check(document.current_revision_id == rid)
            chunks = await unit.chunks.list_for_revision(did, rid)
        parents = {c.chunk_id: _hash(c.content) for c in chunks if c.parent_id is None}
        expected = {
            c.chunk_id: c.parent_id or c.chunk_id
            for c in chunks
            if c.chunk_type != "TEXT_PARENT"
        }
        hits = {}
        async for row in index.iter_revision_projection(did, rid):
            check((row.document_id, row.revision_id) == (did, rid) and row.chunk_id not in hits)
            hits[row.chunk_id] = {
                "context_id": row.parent_id or row.chunk_id,
                "sha256": _hash(row.content),
            }
        check(hits and {k: v["context_id"] for k, v in hits.items()} == expected)
        check(set(expected.values()) <= parents.keys())
        documents[path] = {
            "document_id": did,
            "revision_id": rid,
            "hits": hits,
            "parents": parents,
        }
    return {"pipeline": pipeline, "documents": documents}


async def search(request: Payload, factory: Any, index: Any) -> Payload:
    from atlasrag.config.fingerprint import pipeline_fingerprint
    from atlasrag.domain.ingestion.source import derive_document_id, derive_revision_id
    from atlasrag.domain.requests import LocalRetrievalRequest
    from atlasrag.providers.embedding.qwen import QwenEmbeddingProvider
    from atlasrag.services.local_evidence.fusion import fuse
    from atlasrag.services.local_evidence.profile import LocalEvidenceProfile
    from atlasrag.services.local_evidence.retrieval import (
        BM25Retriever,
        DenseRetriever,
        HybridRetrievalService,
    )
    from atlasrag.services.local_evidence.scope import (
        PublishedRevisionSet,
        PublishedRevisionSnapshotService,
        RetrievalFilterCompiler,
        RetrievalScopeBuilder,
    )

    docs = request["documents"]
    pipeline = pipeline_fingerprint(config(Path.cwd()))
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

    embedding = QwenEmbeddingProvider(device="cuda:0")
    await embedding.initialize(allow_download=False)
    profile = LocalEvidenceProfile()
    engine = HybridRetrievalService(
        scope_builder=RetrievalScopeBuilder(),
        snapshot=ScopedSnapshot(),
        compiler=RetrievalFilterCompiler(),
        dense=DenseRetriever(embedding=embedding, search=index, profile=profile),
        bm25=BM25Retriever(search=index, profile=profile),
    )
    query = request["query"]
    branches = await engine.retrieve(
        LocalRetrievalRequest(original_query=query, retrieval_query=query)
    )
    fused = fuse(branches.dense, branches.bm25, profile=profile)
    check(not fused.degraded)
    for candidate in fused.candidates:
        doc = pairs[candidate.document_id, candidate.revision_id]
        hit = doc["hits"][candidate.chunk_id]
        check(
            hit["context_id"] == (candidate.parent_id or candidate.chunk_id)
            and hit["sha256"] == _hash(candidate.retrieval_text)
        )
    # This is a single-GPU adapter. Release embedding weights before loading BGE.
    del engine, embedding
    gc.collect()
    import torch

    torch.cuda.empty_cache()
    return await expand(query, factory, profile, branches, fused, pairs)


async def expand(
    query: str,
    factory: Any,
    profile: Any,
    branches: Any,
    fused: Any,
    pairs: dict[tuple[str, str], Any],
) -> Payload:
    from atlasrag.providers.reranker.bge import BgeRerankerProvider
    from atlasrag.services.local_evidence.parent_context import ParentContextService
    from atlasrag.services.local_evidence.reranking import RerankerService
    from atlasrag.services.local_evidence.selection import UniqueEvidenceSelector

    reranker = BgeRerankerProvider(device="cuda:0")
    await reranker.initialize(allow_download=False)
    ranked = await RerankerService(provider=reranker, profile=profile).rerank(
        fused, original_query=query
    )
    check(not ranked.degraded and (not ranked.candidates or ranked.ordering == "RERANKER"))
    refs = UniqueEvidenceSelector(profile=profile).select(ranked)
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
    return dict(
        evidence=evidence,
        mode=ranked.retrieval_mode.value,
        ordering=ranked.ordering.value,
        dense_hits=len(branches.dense.candidates),
        bm25_hits=len(branches.bm25.candidates),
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


def main() -> None:
    import psycopg

    sys.addaudithook(_offline)
    source = Path(os.environ["CAIRN_ATLAS_ROOT"]) / "src"
    sys.path.insert(0, str(source))
    import atlasrag

    check(Path(atlasrag.__file__).resolve().parent == source / "atlasrag")
    request = json.load(sys.stdin)
    # The child owns this lease even if its caller is killed. One operation at
    # a time per dedicated AtlasRAG database also bounds local GPU residency.
    with psycopg.connect(
        os.environ["CAIRN_ATLAS_DSN"], autocommit=True, connect_timeout=4
    ) as conn:
        locked = conn.execute("SELECT pg_try_advisory_lock(293922185)").fetchone()
        check(locked and locked[0])
        result = asyncio.run(run(request))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
