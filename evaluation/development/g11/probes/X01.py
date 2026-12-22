"""Positional attribution under context caps, ties and provider anomalies."""

import asyncio

import pytest
from atlasrag.services.local_evidence.profile import LocalEvidenceProfile as Profile
from atlasrag.services.local_evidence.reranking import RerankerService
from atlasrag.services.local_evidence.selection import UniqueEvidenceSelector
from stage6.test_reranking_sufficiency import FakeReranker, candidate, pool


def sample():
    values = []
    for i, (d, r, p) in enumerate(
        [
            ("d", "1", "a"),
            ("d", "1", "a"),
            ("d", "1", "b"),
            ("d", "2", "a"),
            ("d", "1", None),
            ("z", "1", "a"),
            ("d", "1", "a"),
        ]
    ):
        v = candidate("a" if p is None else "repeat", f"passage{i}", 0.1 + i)
        values.append(
            v.model_copy(
                update=dict(
                    parent_id=p,
                    document_id=d,
                    revision_id=r,
                    chunk_type="TABLE" if p is None else "TEXT_CHILD",
                )
            )
        )
    return type(pool()).model_validate(pool().model_copy(update={"candidates": tuple(values)}))


async def rank(base, scores, **kwargs):
    keep = base.model_dump_json()
    provider = FakeReranker(scores)
    out = await RerankerService(provider=provider, profile=Profile(**kwargs)).rerank(
        base, original_query="原文"
    )
    assert base.model_dump_json() == keep
    return out, provider.calls


@pytest.mark.parametrize("n", [-1, 0, 1.0, True, False, "3"])
@pytest.mark.parametrize("key", ["rerank_per_context", "evidence_per_document"])
def test_limits(key, n):
    with pytest.raises(ValueError):
        Profile(**{key: n})


@pytest.mark.asyncio
async def test_binding():
    p = pool()
    out, _ = await rank(p, (0.1, 0.9))
    assert [(c.chunk_id, c.scores.rerank_score) for c in out.candidates] == [
        ("b", 0.9),
        ("a", 0.1),
    ]
    assert out.candidates[0].scores.fusion_score == p.candidates[1].scores.fusion_score


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cap,budget,first",
    [
        (1, 3, [0, 2, 3]),
        (1, 5, [0, 2, 3, 4, 5]),
        (1, 6, [0, 2, 3, 4, 5, 1]),
        (2, 4, [0, 1, 2, 3]),
        (None, 3, [0, 1, 2]),
    ],
)
async def test_cover(cap, budget, first):
    p = sample()
    out, calls = await rank(
        p, [0.2] * budget, rerank_per_context=cap, max_rerank_candidates=budget
    )
    assert calls == [("原文", tuple(f"passage{i}" for i in first))]
    tail = [i for i in range(7) if i not in first]
    assert [x.retrieval_text for x in out.candidates] == [
        f"passage{i}" for i in sorted(first) + tail
    ]
    assert [x.scores.rerank_score for x in out.candidates] == [0.2] * budget + [None] * (
        7 - budget
    )


@pytest.mark.asyncio
async def test_position():
    out, _ = await rank(
        sample(), [0.1, 0.5, 0.2, 0.4, 0.6, 0.8], rerank_per_context=1, max_rerank_candidates=6
    )
    assert [c.scores.fusion_score for c in out.candidates] == [
        1.1,
        5.1,
        2.1,
        4.1,
        3.1,
        0.1,
        6.1,
    ]
    assert [c.scores.rerank_score for c in out.candidates] == [
        0.8,
        0.6,
        0.5,
        0.4,
        0.2,
        0.1,
        None,
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scores",
    [
        (0.1,),
        (0.1, ".2"),
        (float("inf"), 0.1),
        (0.1, True),
        (0.1, float("nan")),
        "01",
        (10**450, 0.5),
    ],
)
async def test_bad_response(scores):
    p = pool()
    out, _ = await rank(p, scores)
    assert out == p.model_copy(update={"degraded": True})


@pytest.mark.asyncio
async def test_provider_recovery():
    p = sample()
    out, _ = await rank(p, None, rerank_per_context=1, max_rerank_candidates=3)
    assert out == p.model_copy(update={"degraded": True})


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [RuntimeError, asyncio.CancelledError])
async def test_escape(error):
    class Fail:
        async def score(self, *args):
            raise error

    with pytest.raises(error):
        await RerankerService(provider=Fail(), profile=Profile()).rerank(
            pool(), original_query="q"
        )


@pytest.mark.parametrize(
    "cap,budget,want",
    [
        (1, 3, [0, 5, 2]),
        (2, 4, [0, 2, 5, 3]),
        (1, 6, [0, 5, 2, 3, 4]),
        (None, 6, [0, 2, 3, 4, 5]),
    ],
)
def test_unique(cap, budget, want):
    p = sample()
    refs = UniqueEvidenceSelector(
        profile=Profile(max_evidence=budget, evidence_per_document=cap)
    ).select(p)
    assert [
        (v.document_id, v.revision_id, v.context_id, v.evidence_type.value) for v in refs
    ] == [
        (
            x.document_id,
            x.revision_id,
            x.parent_id or x.chunk_id,
            "TEXT_PARENT" if x.parent_id else "TABLE",
        )
        for x in (p.candidates[i] for i in want)
    ]
