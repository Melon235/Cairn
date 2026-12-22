"""Gold alignment must separate language normalization from record identity."""

import pytest
from benchmarks.alignment.gold import align_gold_section, alignment_coverage, similarity
from benchmarks.contracts.models import AlignmentConfidence, CanonicalEvidence, GoldSection


def _candidate(ident, content, kind="TEXT_PARENT", doc="d", anchor=None):
    return CanonicalEvidence(
        evidence_id=ident,
        document_id=doc,
        evidence_type=kind,
        content=content,
        source_anchor=anchor,
    )


def _align(*items, text="a b c d e", query="q"):
    gold = GoldSection(doc_id="d", gold_section_id="s", content=text)
    return align_gold_section(query_id=query, gold=gold, candidates=items)


def test_token_boundaries_include_extension_a_and_keep_non_han_words_intact():
    # Each side consists of two Han bigrams, a single Han character, a Greek
    # identifier and a German word. Exactly one bigram differs.
    left = "\u3400\u4dbf一Σ＿１甲 Straße"
    right = "\u3400\u4dbf丁σ_1甲 STRASSE"
    assert similarity(left, right) == pytest.approx(4 / 6)
    assert similarity("一\u9fff二", "一\u9fff，\u9fff二") == 1
    assert similarity("甲乙丙丁", "甲乙，丙丁") == pytest.approx(2 / 3)
    assert similarity("甲，乙", "甲乙") == 0
    assert similarity("甲甲甲甲,Ａ１,Ａ１", "甲甲 a1") == 1
    assert similarity("文a_21文", "文 a_21") == 1
    assert similarity("...", "！") == similarity("…", "甲") == 0


def test_filter_precedes_identity_check_and_ineligible_hits_never_raise_score():
    ignored = (
        _candidate("same", "a b c d e", "TEXT_CHILD"),
        _candidate("same", "a b c d e", "TABLE", doc="other"),
    )
    empty = _align(*ignored)
    assert empty.score == 0 and empty.confidence is AlignmentConfidence.UNRESOLVED
    medium = _align(*ignored, _candidate("same", "a b c"))
    assert medium.score == pytest.approx(0.6)
    assert medium.confidence is AlignmentConfidence.MEDIUM
    assert not medium.aligned_evidence_ids
    weak = _align(_candidate("same", "a b"), *ignored)
    assert weak.score == pytest.approx(0.4)
    assert weak.confidence is AlignmentConfidence.UNRESOLVED


def test_high_threshold_ties_and_low_raw_conflicts():
    high = _candidate("z", "a b c d e", "TABLE", anchor="A1")
    match = _candidate("b", "a b c d")
    other = _candidate("a", "a b c e")
    result = _align(match, other, high, high.model_copy(), match.model_copy())
    assert result.aligned_evidence_ids == ("z", "a", "b")
    assert result.score == 1 and result.confidence is AlignmentConfidence.HIGH
    low = _candidate("dup", "ＡＬＰＨＡ")
    for difference in ({"content": "alpha"}, {"source_anchor": ""}, {"evidence_type": "TABLE"}):
        with pytest.raises(ValueError):
            _align(high, low, match, low.model_copy(update=difference))


def test_medium_boundary_includes_exact_eleven_of_twenty():
    words = [f"w{i}" for i in range(20)]
    text = " ".join(words)
    threshold = _align(_candidate("m", " ".join(words[:11])), text=text)
    assert threshold.confidence is AlignmentConfidence.MEDIUM
    assert threshold.score == pytest.approx(0.55) and threshold.aligned_evidence_ids == ()


def test_coverage_replay_is_exact_and_scoped_by_all_three_ids():
    high = _align(_candidate("a", "a b c d e"), _candidate("b", "a b c d e"))
    medium = _align(_candidate("m", "a b c"), query="other")
    low = _align().model_copy(update={"gold_document_id": "other"})
    low2 = low.model_copy(update={"gold_section_id": "another"})
    rows = (high, low, medium, high.model_copy(), low2, medium.model_copy())
    assert alignment_coverage(rows) == {
        "total": 4,
        "HIGH": 1,
        "MEDIUM": 1,
        "UNRESOLVED": 2,
        "HIGH_rate": 0.25,
        "MEDIUM_rate": 0.25,
        "UNRESOLVED_rate": 0.5,
    }
    for change in (
        {"score": 0.99},
        {"aligned_evidence_ids": ("b", "a")},
        {"aligned_evidence_ids": ("a",)},
    ):
        with pytest.raises(ValueError):
            alignment_coverage((*rows, high.model_copy(update=change)))
    assert alignment_coverage(()) == {
        "total": 0,
        "HIGH": 0,
        "MEDIUM": 0,
        "UNRESOLVED": 0,
        "HIGH_rate": 0.0,
        "MEDIUM_rate": 0.0,
        "UNRESOLVED_rate": 0.0,
    }


def _ranked(*pairs):
    from benchmarks.contracts.models import RankedUnit

    # Metadata deliberately points in a different direction from input order.
    return tuple(
        RankedUnit(document_id=doc, identity=ident, rank=len(pairs) - i, score=float(i))
        for i, (doc, ident) in enumerate(pairs)
    )


def test_section_hits_dedupe_ranked_pairs_before_k_and_can_cover_several_sections():
    from benchmarks.metrics import retrieval

    first = _align(_candidate("primary", "a b c d e"), _candidate("shared", "a b c d", "TABLE"))
    second = _align(_candidate("shared", "a b c d e")).model_copy(
        update={"gold_section_id": "s2"}
    )
    elsewhere = second.model_copy(update={"gold_document_id": "other"})
    weak = _align(_candidate("weak", "a b c")).model_copy(update={"gold_section_id": "s3"})
    rows = (second, first, elsewhere, first.model_copy(), weak)
    ranked = _ranked(
        ("irrelevant", "shared"),
        ("irrelevant", "shared"),
        ("d", "shared"),
        ("d", "primary"),
        ("other", "shared"),
    )
    for k, covered in ((1, 0), (2, 2), (3, 2), (4, 3), (8, 3)):
        result = retrieval.evaluate_aligned_sections(ranked, rows, query_id="q", k=k)
        assert type(result) is dict
        assert result == {"total": 3, "covered": covered, "recall": pytest.approx(covered / 3)}
    assert retrieval.evaluate_strict_evidence(ranked, {"shared": 1}, k=1).hit == 1
    assert retrieval.evaluate_relaxed_document(ranked, {"d": 1}, k=1).hit == 0


def test_section_conflicts_are_query_scoped_and_checked_before_filtering_by_confidence():
    from benchmarks.metrics import retrieval

    chosen = _align(_candidate("hit", "a b c d e"))
    medium = _align(_candidate("hit", "a b c"))
    unrelated = chosen.model_copy(update={"query_id": "skip"})
    rejected = unrelated.model_copy(update={"aligned_evidence_ids": ()})
    ranked = _ranked(("d", "hit"))
    result = retrieval.evaluate_aligned_sections(
        ranked,
        (unrelated, rejected, chosen),
        query_id="q",
        k=1,
    )
    assert result == {"total": 1, "covered": 1, "recall": 1.0}
    for conflict in (
        medium,
        chosen.model_copy(update={"score": 0.9}),
        chosen.model_copy(update={"aligned_evidence_ids": ("second",)}),
    ):
        with pytest.raises(ValueError):
            retrieval.evaluate_aligned_sections(
                ranked,
                (chosen, unrelated, chosen.model_copy(), conflict),
                query_id="q",
                k=1,
            )


def test_section_metric_rejects_invalid_cutoff_even_without_eligible_sections():
    from benchmarks.metrics import retrieval

    class Cutoff(int):
        pass

    rows = (_align(_candidate("m", "a b c")), _align(query="different"))
    empty = {"total": 0, "covered": 0, "recall": 0.0}
    for k in (True, False, Cutoff(2), 0, -1, 1.0, "2", None):
        with pytest.raises(ValueError):
            retrieval.evaluate_aligned_sections((), rows, query_id="q", k=k)
    assert retrieval.evaluate_aligned_sections((), rows, query_id="q", k=1) == empty
    bad = _align(_candidate("x", "a b c d e")).model_copy(update={"aligned_evidence_ids": ()})
    with pytest.raises(ValueError):
        retrieval.evaluate_aligned_sections((), (bad,), query_id="q", k=1)
    assert retrieval.evaluate_aligned_sections((), (bad,), query_id="unrelated", k=1) == empty


def test_real_alignment_keeps_all_high_alternatives_but_a_document_match_alone_is_insufficient():
    from benchmarks.metrics import retrieval

    gold = GoldSection(doc_id="handbook", gold_section_id="s", content="预算结算标准")
    matches = (
        _candidate("child", gold.content, "TEXT_CHILD", "handbook"),
        _candidate("table", "预算结算标准!", "TABLE", "handbook"),
        _candidate("parent", "预算结算标准。附", "TEXT_PARENT", "handbook"),
    )
    row = align_gold_section(query_id="question", gold=gold, candidates=matches)
    assert row.aligned_evidence_ids == ("table", "parent")
    ranking = _ranked(("handbook", "child"), ("appendix", "parent"), ("handbook", "parent"))
    assert retrieval.evaluate_relaxed_document(ranking, {"handbook": 1}, k=1).recall == 1
    assert retrieval.evaluate_aligned_sections(ranking, (row,), query_id="question", k=2) == {
        "total": 1,
        "covered": 0,
        "recall": 0.0,
    }
    assert retrieval.evaluate_aligned_sections(ranking, (row,), query_id="question", k=3) == {
        "total": 1,
        "covered": 1,
        "recall": 1.0,
    }
