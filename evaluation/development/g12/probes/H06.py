import pytest
from benchmarks.alignment import gold as mod
from benchmarks.contracts.models import CanonicalEvidence, GoldSection


def item(text, kind="TEXT_PARENT", key="a", anchor=None):
    return CanonicalEvidence(
        evidence_id=key, document_id="d", content=text, evidence_type=kind, source_anchor=anchor
    )


def align(*items):
    return mod.align_gold_section(
        query_id="q",
        gold=GoldSection(gold_section_id="s", doc_id="d", content="差旅费用报销"),
        candidates=items,
    )


def test_child_cannot_supply_a_parent_score():
    text = item("差旅费用报销办法")
    a = align(text, item("差旅费用报销", "TEXT_CHILD"))
    assert a == align(text)
    assert a.score == pytest.approx(5 / 7)
    assert a.confidence.value == "MEDIUM" and not a.aligned_evidence_ids


def test_conflicting_low_anchor_and_duplicate_high():
    with pytest.raises(ValueError):
        align(item("x", anchor="A"), item("x", anchor="B"))
    a = item("差旅费用报销")
    assert align(a, a, a).aligned_evidence_ids == ("a",)
    assert align(item("差旅费用报销", "TABLE", "c"), a).aligned_evidence_ids == ("a", "c")


def test_alignment_identity_preserves_document():
    one = align(item("差旅费用报销"))
    two = one.model_copy(update={"gold_document_id": "other"})
    result = mod.alignment_coverage((one, one, two))
    assert result["total"] == result["HIGH"] == 2
    with pytest.raises(ValueError):
        mod.alignment_coverage((one, one.model_copy(update={"score": 0.92})))


def test_no_join_between_scripts():
    assert mod.similarity("ＡＢ12差旅", "ab12 差旅") == 1
    assert mod.similarity("甲乙丙丁", "乙丙") == pytest.approx(1 / 3)
    assert mod.similarity("甲 乙", "甲乙") == 0
    assert mod.similarity("甲。甲", "甲") == 1


def test_unique_ranks_cross_document_and_query_isolation():
    from benchmarks.contracts.models import RankedUnit
    from benchmarks.metrics import retrieval

    primary = align(item("差旅费用报销"))
    unrelated = primary.model_copy(update={"query_id": "other"})
    copies = (primary, primary, unrelated, unrelated.model_copy(update={"score": 0.84}))
    r1 = RankedUnit(identity="a", document_id="otherdoc", rank=1)
    r2 = RankedUnit(identity="a", document_id="d", rank=3)
    score = retrieval.evaluate_aligned_sections
    assert score((r1, r1, r2), copies, query_id="q", k=2) == {
        "total": 1,
        "covered": 1,
        "recall": 1.0,
    }
    assert score((r1, r1, r2), copies, query_id="q", k=1) == {
        "total": 1,
        "covered": 0,
        "recall": 0.0,
    }
    with pytest.raises(ValueError):
        score((r1, r1, r2), copies, query_id="other", k=1)
