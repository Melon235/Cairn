"""Sufficiency uses the first candidate behind an actual, fully scoped context."""

import asyncio

import pytest
from atlasrag.domain.enums import (
    CandidateOrdering,
    EvidenceType,
    LocalEvidenceStatus,
    LocalExecutionStatus,
    RetrievalChunkType,
    RetrievalMode,
)
from atlasrag.domain.evidence import LocalEvidence, LocalProvenance, SourceAnchor
from atlasrag.domain.requests import LocalRetrievalRequest
from atlasrag.domain.retrieval import CandidatePool, CandidateScores, RetrievalCandidate
from atlasrag.services.local_evidence.profile import DeterministicSufficiencyProfile
from atlasrag.services.local_evidence.sufficiency import DeterministicEvidenceSufficiency


def _body(key, *, table=False, doc="doc", rev="rev"):
    return LocalEvidence(
        document_id=doc,
        revision_id=rev,
        context_id=key,
        evidence_type=EvidenceType.TABLE if table else EvidenceType.TEXT_PARENT,
        content=f"raw {key} {doc} {rev}",
        provenance=LocalProvenance(
            file_name="report.xlsx",
            relative_source_path="docs/report.xlsx",
            source_anchor=SourceAnchor(sheet_name="Sheet", cell_range="A1:B2")
            if table
            else None,
        ),
    )


def _candidate(item, score=None, *, suffix="1", fusion=None):
    table = item.evidence_type is EvidenceType.TABLE
    return RetrievalCandidate(
        document_id=item.document_id,
        revision_id=item.revision_id,
        chunk_type=RetrievalChunkType.TABLE if table else RetrievalChunkType.TEXT_CHILD,
        chunk_id=item.context_id if table else f"child-{item.context_id}-{suffix}",
        parent_id=None if table else item.context_id,
        retrieval_text="hit",
        scores=CandidateScores(rerank_score=score, fusion_score=fusion),
    )


async def _assess(
    candidates,
    bodies,
    *,
    order=CandidateOrdering.RERANKER,
    degraded=False,
    mode=RetrievalMode.HYBRID,
):
    profile = DeterministicSufficiencyProfile(
        sufficient_rerank_score=0.73,
        ambiguous_rerank_score=0.31,
        minimum_rrf_score=0.026,
    )
    strategy = DeterministicEvidenceSufficiency(profile=profile)
    request = LocalRetrievalRequest(original_query="ask", retrieval_query="rewrite")
    pool = CandidatePool(
        candidates=candidates, ordering=order, retrieval_mode=mode, degraded=degraded
    )
    return await asyncio.wait_for(strategy.assess(request, pool, bodies), 5)


@pytest.mark.asyncio
async def test_first_real_hit_disambiguates_shared_context_across_all_identity_axes():
    parent = _body("same")
    table = _body("same", table=True)
    other_doc = _body("same", doc="other")
    other_rev = _body("same", rev="older")
    candidates = (
        _candidate(_body("missing")),
        _candidate(other_rev, 0.73, suffix="r"),
        _candidate(table, 0.12),
        _candidate(parent, 0.99),
        _candidate(other_rev, 0.05, suffix="r2"),
        _candidate(other_doc, 0.81, suffix="d"),
    )
    supplied = (parent, other_doc, table, parent.model_copy(), other_rev, table.model_copy())
    result = await _assess(candidates, supplied, degraded=True)
    assert result.execution_status is LocalExecutionStatus.DEGRADED
    assert result.evidence_status is LocalEvidenceStatus.SUFFICIENT
    assert result.selected_evidence == (other_rev, table, parent, other_doc)
    assert result.best_available_evidence is None


@pytest.mark.asyncio
async def test_missing_high_hit_and_later_duplicate_do_not_override_low_or_ambiguous_parent():
    first = _body("first")
    second = _body("second", table=True)
    for score, status in (
        (0.31, LocalEvidenceStatus.INSUFFICIENT),
        (0.32, LocalEvidenceStatus.AMBIGUOUS),
        (0.72, LocalEvidenceStatus.AMBIGUOUS),
    ):
        results = await _assess(
            (
                _candidate(_body("first", doc="elsewhere"), 1.0, suffix="absent"),
                _candidate(first, score),
                _candidate(second, 0.95),
                _candidate(first, 0.99, suffix="later"),
            ),
            (second, first, first.model_copy()),
        )
        assert results.execution_status is LocalExecutionStatus.OK
        assert results.evidence_status is status and results.selected_evidence == ()
        expected = first if status is LocalEvidenceStatus.INSUFFICIENT else None
        assert results.best_available_evidence == expected


@pytest.mark.asyncio
async def test_missing_rank_score_and_missing_fusion_score_have_different_contracts():
    first, second = _body("p"), _body("table", table=True)
    absent = _candidate(_body("absent"), 0.99, fusion=0.04)
    later = _candidate(first, 0.94, fusion=0.04, suffix="2")
    supplied = (second, first)
    candidates = (absent, _candidate(first), later, _candidate(second, 0.8, fusion=0.03))
    with pytest.raises(ValueError):
        await _assess(candidates, supplied)
    rrf = await _assess(candidates, supplied, order=CandidateOrdering.RRF)
    assert rrf.evidence_status is LocalEvidenceStatus.INSUFFICIENT
    assert rrf.best_available_evidence == first and not rrf.selected_evidence
    for fusion, enough in ((0.025, False), (0.026, True)):
        hits = (absent, _candidate(second, fusion=fusion), later)
        result = await _assess(hits, (first, second, second), order=CandidateOrdering.RRF)
        if enough:
            assert result.evidence_status is LocalEvidenceStatus.SUFFICIENT
            assert result.selected_evidence == (second, first)
        else:
            assert result.evidence_status is LocalEvidenceStatus.INSUFFICIENT
            assert result.best_available_evidence == second


@pytest.mark.asyncio
async def test_late_conflicts_and_unmatched_bodies_checked_before_every_verdict():
    first, last = _body("top"), _body("tail", table=True)
    changed_anchor = last.provenance.model_copy(
        update={
            "source_anchor": SourceAnchor(sheet_name="Sheet", cell_range="C1:D2"),
        }
    )
    for score in (0.01, 0.5, 0.9):
        candidates = (_candidate(first, score), _candidate(last, 0.1))
        for bad in (
            last.model_copy(update={"content": last.content + " "}),
            last.model_copy(update={"provenance": changed_anchor}),
            _body("tail"),
            _body("tail", table=True, rev="other"),
            _body("tail", table=True, doc="other"),
            _body(candidates[0].chunk_id),
        ):
            with pytest.raises(ValueError):
                await _assess(candidates, (first, last, first.model_copy(), bad))


@pytest.mark.asyncio
async def test_unavailable_short_circuits_conflicts_while_available_empty_stays_insufficient():
    item = _body("orphan")
    conflict = item.model_copy(update={"content": "different"})
    unavailable = await _assess(
        (), (item, conflict), degraded=True, mode=RetrievalMode.UNAVAILABLE
    )
    assert unavailable.execution_status is LocalExecutionStatus.UNAVAILABLE
    assert unavailable.evidence_status is None and unavailable.selected_evidence == ()
    assert unavailable.best_available_evidence is None
    with pytest.raises(ValueError):
        await _assess((), (item,))
    available = await _assess((_candidate(item),), (), degraded=True)
    assert available.execution_status is LocalExecutionStatus.DEGRADED
    assert available.evidence_status is LocalEvidenceStatus.INSUFFICIENT
    assert available.best_available_evidence is None and available.selected_evidence == ()


class _ExpansionTrace:
    """Feed the six-node graph at storage boundaries and inspect its public events."""

    def __init__(self, ranked, expanded, *, order=None, limit=6, scores=None):
        from atlasrag.services.local_evidence.profile import LocalEvidenceProfile

        self.profile = LocalEvidenceProfile(max_evidence=limit)
        self.ranked, self.expanded, self.order = ranked, expanded, order
        self.scores = scores or tuple(0.97 - 0.04 * i for i in range(len(ranked)))
        self.events, self.timeline, self.inputs = [], [], []
        self.refs = ()

    async def retrieve(self, request):
        from atlasrag.domain.enums import RetrievalBranch, RetrievalBranchStatus
        from atlasrag.domain.retrieval import RetrievalBranchResult
        from atlasrag.services.local_evidence.retrieval import HybridRetrieval

        hits = tuple(_candidate(item, suffix=str(i)) for i, item in enumerate(self.ranked))

        def branch(kind):
            return RetrievalBranchResult(
                branch=kind, status=RetrievalBranchStatus.OK, candidates=hits
            )

        return HybridRetrieval(
            dense=branch(RetrievalBranch.DENSE), bm25=branch(RetrievalBranch.BM25)
        )

    async def score(self, query, passages):
        assert query == "ask" and len(passages) == len(self.scores)
        return self.scores

    def select(self, pool):
        from atlasrag.services.local_evidence.selection import UniqueEvidenceSelector

        refs = UniqueEvidenceSelector(profile=self.profile).select(pool)
        if self.order is not None:
            refs = tuple(refs[i] for i in self.order)
        self.timeline.append("selected")
        return refs

    async def expand(self, refs):
        self.refs = tuple(refs)
        self.timeline.append("expanding")
        if isinstance(self.expanded, BaseException):
            raise self.expanded
        self.timeline.append("expanded")
        return self.expanded

    def observe(self, event):
        self.events.append(event)
        self.timeline.append(event.stage.value)

    async def assess(self, request, pool, evidence):
        self.timeline.append("assessing")
        self.inputs.append(tuple(evidence))
        strategy = DeterministicEvidenceSufficiency(profile=DeterministicSufficiencyProfile())
        return await strategy.assess(request, pool, evidence)

    async def run(self):
        from atlasrag.domain.observation import observation_attempt, observation_invocation
        from atlasrag.graphs.local_evidence.subgraph import build_local_evidence_subgraph
        from atlasrag.services.local_evidence.reranking import RerankerService
        from atlasrag.services.local_evidence.service import LocalEvidenceServices

        graph = build_local_evidence_subgraph(
            LocalEvidenceServices(
                retrieval=self,
                reranker=RerankerService(provider=self, profile=self.profile),
                selector=self,
                parent_context=self,
                sufficiency=self,
                profile=self.profile,
                observer=self,
            )
        )
        assert set(graph.get_graph().nodes) == {
            "__start__",
            "retrieve_candidates",
            "fuse_candidates",
            "rerank_candidates",
            "select_evidence",
            "expand_context",
            "assess_sufficiency",
            "__end__",
        }
        request = LocalRetrievalRequest(original_query="ask", retrieval_query="rewrite")
        with observation_invocation("trace-A"), observation_attempt(2):
            output = await asyncio.wait_for(graph.ainvoke({"request": request}), 10)
        return output["result"]


@pytest.mark.asyncio
async def test_graph_observes_selector_order_after_expansion_but_decides_in_candidate_order():
    parent, table = _body("shared"), _body("shared", table=True)
    another = _body("shared", rev="second")
    distinct = _body("distinct", doc="other")
    missing = _body("missing")
    trace = _ExpansionTrace(
        (missing, parent, table, distinct, another),
        (another, table, distinct, parent, table.model_copy(), another.model_copy()),
        order=(3, 0, 2, 4, 1),
    )
    result = await trace.run()
    assert [r.context_id for r in trace.refs] == [
        "distinct",
        "missing",
        "shared",
        "shared",
        "shared",
    ]
    assert trace.inputs == [(distinct, table, another, parent)]
    assert trace.timeline == [
        "DENSE",
        "BM25",
        "FUSION",
        "RERANKER",
        "selected",
        "expanding",
        "expanded",
        "EVIDENCE",
        "assessing",
        "SUFFICIENCY",
    ]
    event = trace.events[-2]
    assert event.status == "OK" and event.selected_identities == (
        "distinct",
        "shared",
        "shared",
        "shared",
    )
    assert (event.invocation_id, event.attempt_index) == ("trace-A", 2)
    assert result.evidence_status is LocalEvidenceStatus.SUFFICIENT
    assert result.selected_evidence == (parent, table, distinct, another)
    assert trace.events[-1].selected_identities == ("shared", "shared", "distinct", "shared")


@pytest.mark.asyncio
async def test_graph_distinguishes_no_bodies_from_insufficient_expanded_bodies():
    missing, weak = _body("missing"), _body("weak")
    for supplied in ((), (weak, weak.model_copy())):
        trace = _ExpansionTrace((missing, weak), supplied, scores=(0.99, 0.2))
        result = await trace.run()
        assert result.evidence_status is LocalEvidenceStatus.INSUFFICIENT
        assert result.best_available_evidence == (weak if supplied else None)
        assert trace.inputs == [(weak,) if supplied else ()]
        assert trace.timeline[-4:] == ["expanded", "EVIDENCE", "assessing", "SUFFICIENCY"]
        events = [e for e in trace.events if e.stage.value == "EVIDENCE"]
        assert len(events) == 1 and events[0].status == "OK"
        assert events[0].selected_identities == (("weak",) if supplied else ())
        assert trace.events[-1].selected_identities == ()


@pytest.mark.asyncio
async def test_graph_rejects_unselected_pool_member_even_when_context_id_matches():
    first, second = _body("shared"), _body("allowed")
    for excluded in (
        _body("shared", doc="other"),
        _body("shared", rev="other"),
        _body("shared", table=True),
        _body("third"),
    ):
        trace = _ExpansionTrace((first, second, excluded), (second, first, excluded), limit=2)
        with pytest.raises(ValueError):
            await trace.run()
        assert len(trace.refs) == 2
        assert not trace.inputs
        assert [e.stage.value for e in trace.events] == ["DENSE", "BM25", "FUSION", "RERANKER"]


@pytest.mark.asyncio
async def test_graph_expansion_failure_and_late_conflicting_replays_never_publish_selection():
    a, b = _body("parent"), _body("table", table=True)
    provenance = b.provenance.model_copy(update={"section_path": ("different",)})
    for supplied, error in (
        (LookupError("expansion failed"), LookupError),
        ((b, a, b.model_copy(), b.model_copy(update={"provenance": provenance})), ValueError),
        ((a, b, a.model_copy(update={"content": "modified"})), ValueError),
    ):
        trace = _ExpansionTrace((a, b), supplied)
        with pytest.raises(error):
            await trace.run()
        assert "expanding" in trace.timeline
        assert "EVIDENCE" not in trace.timeline and "SUFFICIENCY" not in trace.timeline
        assert not trace.inputs
