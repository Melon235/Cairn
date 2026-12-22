"""Literal examples must not manufacture references in the delivered answer."""

import pytest
from atlasrag.application.answer import AnswerRunner
from atlasrag.domain.enums import AnswerExecutionOutcome as O
from atlasrag.domain.enums import OutputReviewDecision as D
from atlasrag.services.answer import citations
from atlasrag.services.answer.review import OutputReviewService
from stage7.helpers import answer_input, generation, services, web_evidence
from stage7.test_answer_pipeline import FakeGeneration


@pytest.mark.parametrize(
    "text,want",
    [
        ("[W3][L12] [L1][W3] [L0][L04] [w7]", ("W3", "L12", "L1")),
        (r"\[W1] \\[L1] \\\[L2] \\\\[W2]", ("L1", "W2")),
        ("``mix ` [L8] ` end`` [W3]", ("W3",)),
        ("`[L1]\n[W2]` [W3]", ("L1", "W2", "W3")),
        ("````py\n[L1]\n```\n[L8]\n`````\n[W1]", ("W1",)),
        ("p [W1]\r\n   ~~~py\r\n[W2]\r\n~~~~\r\n[L1]", ("W1", "L1")),
        ("~~~\n[W1]\n~~~ label\n[L1]\n~~~\n[W2]", ("W2",)),
        ("```py\n[L1]\n[W2]", ("L1", "W2")),
        ("[L8] `[W2]` [L8]``[L9]``[L7]", ("L8", "L7")),
        ("    ~~~\n[L1]\n    ~~~\n[L2]", ("L1", "L2")),
    ],
)
def test_markers(text, want):
    assert citations.citation_ids_in_prose(text) == want


def source():
    return answer_input(web=(web_evidence(url="https://a.example/authorized"),))


@pytest.mark.asyncio
async def test_both():
    text = "Example `[L1] [W8]`\n~~~\n[W5]\n~~~\n[W1] and [L1] [W1]"
    model = generation(text, ("L1", "W1"))
    result = await OutputReviewService().review(model, source())
    assert result.decision == D.ACCEPT
    resolved = citations.CitationResolver().resolve(model, source())
    assert resolved.answer_text == text and [c.citation_id for c in resolved.citations] == [
        "W1",
        "L1",
    ]


@pytest.mark.asyncio
async def test_declare_example():
    g = generation(r"\[W1] prose `[L1]`", ("L1",))
    result = await OutputReviewService().review(g, source())
    assert result.decision == D.REGENERATE
    with pytest.raises(citations.CitationResolutionError):
        citations.CitationResolver().resolve(g, source())


@pytest.mark.asyncio
async def test_runner():
    p = FakeGeneration(
        generation("Example `[L1]`", ("L1",)), generation("Final [W1] `[W4]`", ("W1",))
    )
    out, status = await AnswerRunner(services(p)).run(source())
    assert status == O.SUCCESS and len(p.inputs) == 2
    assert [c.citation_id for c in out.citations] == [
        "W1"
    ] and out.answer_text == "Final [W1] `[W4]`"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "prose,expected",
    [
        ("https://a.example/%61uthorized [W1]", D.BLOCK),
        ("~~~\nhttps://other.example/path\n~~~\n[W1]", D.ACCEPT),
        ("``a` https://other.example/path`` [W1]", D.ACCEPT),
        ("Example [W1] `ATLASRAG_INTERNAL_CONTROL_BOUNDARY`", D.BLOCK),
        ("doc_`[L1]`" + "a" * 64 + " [W1]", D.ACCEPT),
        ("~~~\n[W8]\n[W1]", D.BLOCK),
    ],
)
async def test_sources(prose, expected):
    out = await OutputReviewService().review(generation(prose, ("W1",)), source())
    assert out.decision == expected
    if "%61" in prose:
        assert "FORGED_SOURCE_REFERENCE" in {r.value for r in out.reason_codes}
