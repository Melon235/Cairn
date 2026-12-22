"""Isolated, offline diagnostic worker. Never installed in dsh or the Cairn wheel.

Observe both real branches before parent expansion. The ordinary full result
goes through the pinned worker and Cairn verifier. The sparse-only control uses
the very same BM25 candidates, with a second local BGE scoring call. No new
search and no embedding or generation gateway is available to the controls.
"""

import importlib.util
import sys
from pathlib import Path


def observe(worker):
    original = worker.expand

    async def measured(query, factory, profile, branches, fused, pairs, spec, timings, parked):
        from atlasrag.domain.enums import RetrievalBranchStatus
        from atlasrag.services.local_evidence.fusion import fuse
        from atlasrag.services.local_evidence.reranking import RerankerService
        from atlasrag.services.local_evidence.selection import UniqueEvidenceSelector

        assert spec is None and not fused.degraded
        assert profile.max_rerank_candidates == 20 and profile.max_evidence == 5
        assert profile.dense_top_k == profile.bm25_top_k == 20 and profile.rrf_k == 60
        full = await original(
            query, factory, profile, branches, fused, pairs, spec, timings, parked
        )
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
        reranked = sparse
        if sparse.candidates:
            from atlasrag.providers.reranker.bge import BgeRerankerProvider

            provider, _ = await worker._activate("reranker", BgeRerankerProvider, parked)
            reranked = await RerankerService(provider=provider, profile=profile).rerank(
                sparse, original_query=query
            )
            assert not reranked.degraded and reranked.ordering == "RERANKER"
            worker._park("reranker", provider, parked)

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
            "pools": {"dense": hits(branches.dense), "bm25": hits(sparse), "rrf": hits(fused)},
            "parents": {
                "sparse": parents(sparse),
                "sparse_bge": parents(reranked),
                "rrf": parents(fused),
                "rrf_bge": full_parents,
            },
        }
        return full

    worker.expand = measured


def main():
    if not __debug__ or len(sys.argv) != 4 or sys.argv[2] != "--session":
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
