"""Pinned selector and rerank service. Only scoring and parent storage are replaced."""

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch


async def exercise():
    sys.path[:0] = [str(Path(sys.argv[1]) / "src"), sys.argv[2]]
    import atlas_worker as worker
    from atlasrag.domain.retrieval import CandidatePool, CandidateScores, RetrievalCandidate
    from atlasrag.providers.reranker.bge import BgeRerankerProvider
    from atlasrag.services.local_evidence.parent_context import ParentContextService
    from atlasrag.services.local_evidence.profile import LocalEvidenceProfile
    from atlasrag.services.local_evidence.retrieval import BM25Retriever, DenseRetriever
    from atlasrag.services.local_evidence.scope import PublishedRevision, PublishedRevisionSet

    parents = "a1 a1 a2 a3 a4 a5 b1 c1 a1".split()
    hits = []
    pairs = {}
    for pos, key in enumerate(parents):
        doc = key[0]
        pairs.setdefault((doc, "v"), {"source_group": doc, "parents": {}})["parents"][key] = (
            worker._hash(key)
        )
        hits.append(
            RetrievalCandidate(
                document_id=doc,
                revision_id="v",
                parent_id=key,
                chunk_id=f"hit{pos}",
                retrieval_text=key,
                chunk_type="TEXT_CHILD",
                scores=CandidateScores(fusion_score=1 / (pos + 1)),
            )
        )
    fused = CandidatePool(
        candidates=tuple(hits), retrieval_mode="HYBRID", ordering="RRF", degraded=False
    )
    branches = SimpleNamespace(dense=fused, bm25=fused)
    profile = LocalEvidenceProfile(max_rerank_candidates=7)

    async def read(refs):
        assert len(refs) == 5
        return [SimpleNamespace(**r.model_dump(), content=r.context_id) for r in refs]

    async def expand(spec=None):
        return await worker.expand("question", None, profile, branches, fused, pairs, spec, {})

    with (
        patch.object(ParentContextService, "expand", side_effect=read),
        patch.object(BgeRerankerProvider, "initialize", new_callable=AsyncMock) as init,
        patch.object(
            BgeRerankerProvider, "score", return_value=(0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3)
        ),
    ):
        result = await expand()
        docs = result["evidence"]
        assert [d["context_id"] for d in docs] == ["a1", "b1", "a2", "a3", "a4"]
        assert docs[0]["retrieval_chunk_ids"] == ["hit0", "hit1", "hit8"]
        assert docs[0]["scores"]["rerank_score"] == 0.9
        assert docs[0]["scores"]["fusion_score"] == 1
        assert not result["degraded"] and result["ordering"] == "RERANKER"
        init.side_effect = OSError()
        degraded = await expand()
        assert degraded["degraded"] and degraded["ordering"] == "RRF"
        original = ["a1", "a2", "a3", "a4", "a5"]
        assert [d["context_id"] for d in degraded["evidence"]] == original
        # A shorter listwise request must not promote the first uncovered document.
        ranked = fused.model_copy(update={"ordering": type(fused.ordering).RERANKER})
        trace = {"covered": 6, "runtime_fingerprint": "f" * 64}
        with patch.object(worker, "listwise", return_value=(ranked, trace)):
            short = await expand({})
        assert [d["context_id"] for d in short["evidence"]] == original

        # Deliberate vector-only retrieval must skip the entire sparse and
        # reranking path, even when the encoder returns plenty of evidence.
        published = PublishedRevisionSet(
            revisions=(
                PublishedRevision(
                    document_id="doc_" + "1" * 64,
                    revision_id="rev_" + "2" * 64,
                    file_name="doc.md",
                    source_type="markdown",
                ),
            )
        )
        snapshot = SimpleNamespace(load=AsyncMock(return_value=published))
        response = SimpleNamespace(
            branch="DENSE",
            status="OK",
            candidates=tuple(
                hit.model_copy(update={"scores": CandidateScores(dense_score=1 / (i + 1))})
                for i, hit in enumerate(hits)
            ),
        )
        init.reset_mock()
        with (
            patch.object(DenseRetriever, "retrieve", return_value=response) as dense,
            patch.object(BM25Retriever, "retrieve", side_effect=AssertionError) as sparse,
            patch.object(worker, "listwise", side_effect=AssertionError),
        ):
            pool, none = await worker._retrieve_pool(
                "question", None, None, profile, snapshot, True
            )
            assert none is None
            assert dense.await_args.kwargs["published"] is published
            assert (
                published.revisions[0].revision_id
                in dense.await_args.kwargs["filter_expression"]
            )
            vector = await worker.expand("question", None, profile, none, pool, pairs, None, {})
            sparse.assert_not_called()
            init.assert_not_called()
        assert vector["runtime_fingerprint"] != result["runtime_fingerprint"]
        assert vector["dense_hits"] == len(hits) and vector["bm25_hits"] == 0
        assert vector["ordering"] == "DENSE" and not vector["degraded"]
        assert vector["mode"] == "DENSE_ONLY" and vector["rerank_trace"] is None
        assert [d["context_id"] for d in vector["evidence"]] == ["a1", "b1", "c1", "a2", "a3"]
        assert vector["evidence"][0]["retrieval_chunk_ids"] == ["hit0", "hit1", "hit8"]
        assert short["evidence"][0]["retrieval_chunk_ids"] == ["hit0", "hit1", "hit8"]


if __name__ == "__main__":
    asyncio.run(exercise())
