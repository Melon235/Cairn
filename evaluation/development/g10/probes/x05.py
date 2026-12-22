"""Branch fidelity and parent evidence boundaries, using public DTOs only."""

from dataclasses import FrozenInstanceError

import pytest
from atlasrag.domain.enums import (
    CandidateOrdering,
    EvidenceType,
    RetrievalBranch,
    RetrievalBranchStatus,
    RetrievalChunkType,
    RetrievalMode,
)
from atlasrag.domain.errors import CanonicalDataError, InvariantViolationError
from atlasrag.domain.retrieval import CandidatePool
from stage6.test_fusion import branch, candidate
from stage6.test_selection import candidate as hit


@pytest.mark.parametrize(
    ("key", "bad"),
    [
        ("dense_top_k", False),
        ("bm25_top_k", 0),
        ("max_rerank_candidates", -1),
        ("max_evidence", "3"),
        ("rrf_k", 2.0),
        ("rrf_k", True),
    ],
)
def test_strict_and_frozen_profile(key, bad):
    from atlasrag.services.local_evidence.profile import LocalEvidenceProfile

    p = LocalEvidenceProfile()
    assert (p.dense_top_k, p.bm25_top_k, p.rrf_k, p.max_rerank_candidates, p.max_evidence) == (
        20,
        20,
        60,
        20,
        5,
    )
    with pytest.raises((ValueError, TypeError)):
        LocalEvidenceProfile(**{key: bad})
    with pytest.raises((ValueError, AttributeError, FrozenInstanceError, TypeError)):
        p.max_evidence = 1


@pytest.mark.parametrize(
    "collision",
    ["parent_id", "document_id", "revision_id", "retrieval_text", "table", "repeat", "swapped"],
)
def test_identity_must_be_consistent_across_branches(collision):
    from atlasrag.services.local_evidence.fusion import fuse
    from atlasrag.services.local_evidence.profile import LocalEvidenceProfile

    original = candidate("item", score=0.2)
    other = candidate("item", bm25=3.0)
    if collision == "table":
        other = other.model_copy(
            update={"parent_id": None, "chunk_type": RetrievalChunkType.TABLE}
        )
    elif collision not in ("repeat", "swapped"):
        other = other.model_copy(update={collision: "different"})
    left = branch(
        RetrievalBranch.DENSE,
        RetrievalBranchStatus.OK,
        (original,) * (2 if collision == "repeat" else 1),
    )
    right = branch(RetrievalBranch.BM25, RetrievalBranchStatus.OK, (other,))
    if collision == "swapped":
        with pytest.raises(InvariantViolationError):
            fuse(right, left, profile=LocalEvidenceProfile())
    else:
        with pytest.raises(CanonicalDataError):
            fuse(left, right, profile=LocalEvidenceProfile())


def test_rrf_tie_uses_best_rank_before_id_and_no_early_limit():
    from atlasrag.services.local_evidence.fusion import fuse
    from atlasrag.services.local_evidence.profile import LocalEvidenceProfile

    profile = LocalEvidenceProfile(
        rrf_k=1, max_rerank_candidates=1, dense_top_k=1, bm25_top_k=1
    )
    left = branch(
        RetrievalBranch.DENSE,
        RetrievalBranchStatus.OK,
        tuple(candidate(i, score=0.2) for i in "zba"),
    )
    right = branch(
        RetrievalBranch.BM25,
        RetrievalBranchStatus.OK,
        tuple(candidate(i, bm25=3.0) for i in "cya"),
    )
    pool = fuse(left, right, profile=profile)
    assert [c.chunk_id for c in pool.candidates] == list("czaby")
    assert [c.scores.fusion_score for c in pool.candidates] == pytest.approx(
        [0.5, 0.5, 0.5, 1 / 3, 1 / 3]
    )
    for item in pool.candidates:
        assert item.scores.dense_score == (0.2 if item.chunk_id in "zba" else None)
        assert item.scores.bm25_score == (3.0 if item.chunk_id in "cya" else None)


@pytest.mark.parametrize("dense", list(RetrievalBranchStatus))
@pytest.mark.parametrize(
    "sparse", [RetrievalBranchStatus.EMPTY, RetrievalBranchStatus.UNAVAILABLE]
)
def test_empty_is_not_downtime(dense, sparse):
    from atlasrag.services.local_evidence.fusion import fuse
    from atlasrag.services.local_evidence.profile import LocalEvidenceProfile

    rows = (
        (candidate("h", score=0.7), candidate("c", score=0.4))
        if dense == RetrievalBranchStatus.OK
        else ()
    )
    pool = fuse(
        branch(RetrievalBranch.DENSE, dense, rows),
        branch(RetrievalBranch.BM25, sparse),
        profile=LocalEvidenceProfile(),
    )
    d = dense != RetrievalBranchStatus.UNAVAILABLE
    s = sparse != RetrievalBranchStatus.UNAVAILABLE
    mode, order = {
        (True, True): ("HYBRID", "RRF"),
        (True, False): ("DENSE_ONLY", "DENSE"),
        (False, True): ("BM25_ONLY", "BM25"),
        (False, False): ("UNAVAILABLE", "RRF"),
    }[d, s]
    assert pool.degraded == (not d or not s)
    assert pool.retrieval_mode == RetrievalMode(mode) and pool.ordering == CandidateOrdering(
        order
    )
    if not s:
        assert pool.candidates == rows
    elif rows:
        assert [c.scores.fusion_score for c in pool.candidates] == pytest.approx(
            [1 / 61, 1 / 62]
        )


def test_evidence_keys_include_type_document_and_revision_before_limit():
    from atlasrag.services.local_evidence.profile import LocalEvidenceProfile
    from atlasrag.services.local_evidence.selection import UniqueEvidenceSelector

    pool = CandidatePool(
        candidates=(
            hit("a", "same"),
            hit("b", "same"),
            hit("c", "same").model_copy(update={"revision_id": "rev-2"}),
            hit("d", "same").model_copy(update={"document_id": "doc-2"}),
            hit("same", None, RetrievalChunkType.TABLE),
            hit("e", "overflow"),
        ),
        retrieval_mode=RetrievalMode.HYBRID,
        ordering=CandidateOrdering.RRF,
        degraded=False,
    )
    result = UniqueEvidenceSelector(profile=LocalEvidenceProfile(max_evidence=4)).select(pool)
    assert isinstance(result, tuple)
    assert [(r.context_id, r.evidence_type, r.document_id, r.revision_id) for r in result] == [
        ("same", EvidenceType.TEXT_PARENT, "doc-1", "rev-1"),
        ("same", EvidenceType.TEXT_PARENT, "doc-1", "rev-2"),
        ("same", EvidenceType.TEXT_PARENT, "doc-2", "rev-1"),
        ("same", EvidenceType.TABLE, "doc-1", "rev-1"),
    ]
