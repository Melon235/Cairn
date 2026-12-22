import pytest
from atlasrag.domain.enums import CandidateOrdering, LocalEvidenceStatus
from atlasrag.domain.requests import LocalRetrievalRequest
from atlasrag.domain.retrieval import CandidateScores
from atlasrag.services.local_evidence.profile import DeterministicSufficiencyProfile
from atlasrag.services.local_evidence.sufficiency import DeterministicEvidenceSufficiency
from stage6 import test_reranking_sufficiency as sample


async def assess(*bodies):
    original = sample.pool()
    first = original.candidates[0].model_copy(
        update={"scores": CandidateScores(rerank_score=0.95)}
    )
    second = original.candidates[1].model_copy(
        update={"parent_id": "other", "scores": CandidateScores(rerank_score=0.05)}
    )
    group = original.model_copy(
        update={"candidates": (first, second), "ordering": CandidateOrdering.RERANKER}
    )
    strategy = DeterministicEvidenceSufficiency(
        profile=DeterministicSufficiencyProfile(
            sufficient_rerank_score=0.7, ambiguous_rerank_score=0.2
        )
    )
    return await strategy.assess(
        LocalRetrievalRequest(original_query="q", retrieval_query="r"), group, bodies
    )


@pytest.mark.asyncio
async def test_missing_parent_cannot_donate_its_score():
    (first,) = sample.evidence()
    second = first.model_copy(update={"context_id": "other"})
    assert (await assess(first)).evidence_status is LocalEvidenceStatus.SUFFICIENT
    low = await assess(second)
    assert low.evidence_status is LocalEvidenceStatus.INSUFFICIENT
    assert low.best_available_evidence == second
    assert (await assess()).best_available_evidence is None


@pytest.mark.asyncio
async def test_reverse_input_and_duplicate():
    (first,) = sample.evidence()
    second = first.model_copy(update={"context_id": "other"})
    result = await assess(second, second, first, second)
    assert result.selected_evidence == (first, second)


@pytest.mark.asyncio
async def test_check_the_last_body_even_after_a_strong_hit():
    (first,) = sample.evidence()
    second = first.model_copy(update={"context_id": "other"})
    alt = second.provenance.model_copy(update={"section_path": ("different",)})
    with pytest.raises(ValueError):
        await assess(first, second, second.model_copy(update={"provenance": alt}))
    with pytest.raises(ValueError):
        await assess(first, second.model_copy(update={"revision_id": "changed"}))


@pytest.mark.asyncio
async def test_graph_passes_actual_material_to_observer_and_strategy():
    from dataclasses import replace

    from atlasrag.domain.observation import ObservationStage
    from stage6 import test_local_evidence_graph as fixture

    second = fixture.REF.model_copy(update={"context_id": "absent"})
    calls = []

    class Selector:
        def select(self, pool):
            return (second, fixture.REF)

    class Parent:
        async def expand(self, refs):
            calls.append(("expanded", len(refs)))
            return (fixture.EVIDENCE, fixture.EVIDENCE)

    class Observe:
        def observe(self, event):
            if event.stage is ObservationStage.EVIDENCE:
                calls.append(("event", event.selected_identities))

    class Verify(fixture.FakeSufficiency):
        async def assess(self, request, pool, evidence):
            calls.append(("assess", len(evidence)))
            return await super().assess(request, pool, evidence)

    services = replace(
        fixture.services(),
        selector=Selector(),
        parent_context=Parent(),
        sufficiency=Verify(),
        observer=Observe(),
    )
    await fixture.LocalEvidenceRunner(services).run(
        LocalRetrievalRequest(original_query="q", retrieval_query="r")
    )
    assert calls == [("expanded", 2), ("event", (fixture.REF.context_id,)), ("assess", 1)]
