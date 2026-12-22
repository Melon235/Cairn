"""Exercise bounded recovery and real citation ordering under a local generator."""

import pytest
from atlasrag.domain.enums import AnswerExecutionOutcome
from stage7.helpers import answer_input, generation, services, web_evidence
from stage7.test_answer_pipeline import FakeGeneration


@pytest.mark.parametrize("value", [-1, 4])
def test_regeneration_range(value):
    from atlasrag.services.answer.profile import AnswerProfile

    with pytest.raises((ValueError, TypeError)):
        AnswerProfile(max_regenerations=value)


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [0, 1, 2, 3])
async def test_last_allowed_response_and_fresh_markers(limit):
    from atlasrag.application.answer import AnswerRunner
    from atlasrag.providers.generation.base import GenerationProtocolError
    from atlasrag.services.answer.profile import AnswerProfile

    pending = [
        generation("Discard [L1].", ()) if i % 2 == 0 else GenerationProtocolError("empty")
        for i in range(limit)
    ]
    provider = FakeGeneration(
        *pending, generation("Web [W1] and [L1], web [W1].", ("L1", "W1"))
    )
    runner = AnswerRunner(services(provider, profile=AnswerProfile(max_regenerations=limit)))
    result, status = await runner.run(answer_input(web=(web_evidence(),)))
    assert len(provider.inputs) == limit + 1
    assert status is AnswerExecutionOutcome.SUCCESS
    assert [r.citation_id for r in result.citations] == ["W1", "L1"]
    assert "Discard" not in result.answer_text


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [0, 2, 3])
async def test_stop_after_bounded_mismatch(limit):
    from atlasrag.application.answer import AnswerRunner
    from atlasrag.services.answer.profile import AnswerProfile

    provider = FakeGeneration(*([generation("Discard [L1].", ())] * 4))
    runner = AnswerRunner(services(provider, profile=AnswerProfile(max_regenerations=limit)))
    response, status = await runner.run(answer_input())
    assert len(provider.inputs) == limit + 1
    assert status is AnswerExecutionOutcome.SAFE_FAILURE
    assert response.answer_text.strip() and "Discard" not in response.answer_text
    assert response.citations == ()


def test_resolver_must_check_known_set_too():
    from atlasrag.services.answer.citations import CitationResolutionError, CitationResolver

    with pytest.raises(CitationResolutionError):
        CitationResolver().resolve(
            generation("Local [L1].", ("W1",)), answer_input(web=(web_evidence(),))
        )


@pytest.mark.asyncio
async def test_compressor_is_used_and_fallback_keeps_generated_text():
    from atlasrag.application.answer import AnswerRunner
    from atlasrag.services.answer.compression import CompressionError

    calls = []

    class Broken:
        async def prepare(self, source):
            calls.append(source)
            raise CompressionError

    text = "Full answer with local evidence [L1]."
    provider = FakeGeneration(generation(text, ("L1",)))
    s = services(provider)
    runner = AnswerRunner(
        type(s)(
            compression=Broken(),
            builder=s.builder,
            generation=provider,
            review=s.review,
            resolver=s.resolver,
            profile=s.profile,
        )
    )
    source = answer_input()
    response, outcome = await runner.run(source)
    assert calls == [source]
    assert outcome is AnswerExecutionOutcome.SUCCESS
    assert response.answer_text == text
    assert (
        provider.inputs[0].local_knowledge[0].content
        == source.local_evidence[0].evidence.content
    )
