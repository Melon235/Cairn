"""Isolated, offline diagnostic worker. Never installed in dsh or the Cairn wheel.

Use the actual branches of one verified search. Re-score each single-branch
pool with the same local BGE and the original query. No additional searches.
Instrumentation affects only this private worker, never the real timing run.
"""

import importlib.util
import sys
import time
from pathlib import Path
from unittest.mock import patch


def observe(worker):
    original = worker.expand
    search = worker.search
    clocks = {}

    def measured_call(cls, attr, key):
        call = getattr(cls, attr)

        async def timed(*args, **kwargs):
            start = time.perf_counter()
            result = await call(*args, **kwargs)
            assert key not in clocks
            clocks[key] = round((time.perf_counter() - start) * 1000, 3)
            return result

        return patch.object(cls, attr, timed)

    async def instrumented(*args, **kwargs):
        from atlasrag.providers.embedding.qwen import QwenEmbeddingProvider
        from atlasrag.services.local_evidence.retrieval import BM25Retriever, DenseRetriever

        clocks.clear()
        with (
            measured_call(DenseRetriever, "retrieve", "vector_ms"),
            measured_call(BM25Retriever, "retrieve", "bm25_ms"),
            measured_call(QwenEmbeddingProvider, "embed_query", "embed_ms"),
        ):
            return await search(*args, **kwargs)

    async def measured(query, factory, profile, branches, fused, pairs, spec, timings, parked):
        from atlasrag.domain.enums import RetrievalBranchStatus
        from atlasrag.services.local_evidence.fusion import fuse
        from atlasrag.services.local_evidence.reranking import RerankerService
        from atlasrag.services.local_evidence.selection import UniqueEvidenceSelector

        assert spec is None and not fused.degraded
        assert profile.max_rerank_candidates == 20 and profile.max_evidence == 5
        assert profile.dense_top_k == profile.bm25_top_k == 20 and profile.rrf_k == 60
        from atlasrag.providers.reranker.bge import BgeRerankerProvider

        with measured_call(BgeRerankerProvider, "score", "bge_ms"):
            full = await original(
                query, factory, profile, branches, fused, pairs, spec, timings, parked
            )
        assert len(clocks) == 4 and timings["reranker_reused"] == timings["embedding_reused"]
        assert full["ordering"] == "RERANKER" and not full["degraded"] and full["dense_hits"]
        sparse = fuse(
            branches.dense.model_copy(
                update={"status": RetrievalBranchStatus.EMPTY, "candidates": ()}
            ),
            branches.bm25,
            profile=profile,
        )
        assert not sparse.degraded
        assert tuple(c.chunk_id for c in sparse.candidates) == tuple(
            c.chunk_id for c in branches.bm25.candidates
        )
        dense = fuse(
            branches.dense,
            branches.bm25.model_copy(
                update={"status": RetrievalBranchStatus.EMPTY, "candidates": ()}
            ),
            profile=profile,
        )
        assert not dense.degraded
        assert tuple(c.chunk_id for c in dense.candidates) == tuple(
            c.chunk_id for c in branches.dense.candidates
        )

        async def score(pool):
            if not pool.candidates:
                return pool
            provider, _ = await worker._activate("reranker", BgeRerankerProvider, parked)
            reranked = await RerankerService(provider=provider, profile=profile).rerank(
                pool, original_query=query
            )
            assert not reranked.degraded and reranked.ordering == "RERANKER"
            worker._park("reranker", provider, parked)
            assert sorted(c.chunk_id for c in pool.candidates) == sorted(
                c.chunk_id for c in reranked.candidates
            )
            return reranked

        sparse_bge = await score(sparse)
        dense_bge = await score(dense)

        def group(c):
            return pairs[c.document_id, c.revision_id]["source_group"]

        def parents(pool):
            # Equal diversity handling in all arms. Even in the unscored arms the
            # same prefix gets source rounds. Never treat these as a runtime fallback.
            n = max(1, len(pool.candidates))
            opts = profile.model_copy(update={"max_evidence": n})
            refs = UniqueEvidenceSelector(profile=opts).select(pool)
            chosen = worker._source_rounds(
                refs,
                pool.candidates[: profile.max_rerank_candidates],
                pairs,
                profile.max_evidence,
            )
            out = []
            for parent in chosen:
                c = next(
                    c
                    for c in pool.candidates
                    if (c.document_id, c.revision_id, c.parent_id or c.chunk_id)
                    == (parent.document_id, parent.revision_id, parent.context_id)
                )
                out.append([group(c), c.scores.rerank_score])
            return out

        def hits(pool):
            return [group(c) for c in pool.candidates[: profile.max_rerank_candidates]]

        full_parents = [
            [
                pairs[p["document_id"], p["revision_id"]]["source_group"],
                p["scores"].get("rerank_score"),
            ]
            for p in full["evidence"]
        ]
        full["paired_controls"] = {
            "branch_ms": dict(clocks),
            "pools": {"dense": hits(dense), "bm25": hits(sparse), "rrf": hits(fused)},
            "parents": {
                "sparse": parents(sparse),
                "sparse_bge": parents(sparse_bge),
                "dense": parents(dense),
                "dense_bge": parents(dense_bge),
                "rrf": parents(fused),
                "rrf_bge": full_parents,
            },
        }
        return full

    worker.search = instrumented
    worker.expand = measured


def main():
    if not __debug__ or len(sys.argv) != 4 or sys.argv[2] != "--gpu-session":
        raise RuntimeError("Private diagnostic worker only")
    path = Path(sys.argv.pop(1))
    assert path.name == "atlas_worker.py"
    spec = importlib.util.spec_from_file_location("worker", path)
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    observe(worker)
    worker.main()


if __name__ == "__main__":
    main()
