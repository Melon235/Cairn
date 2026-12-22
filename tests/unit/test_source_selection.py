from types import SimpleNamespace

import pytest

from cairn.atlas_worker import _source_rounds


def select(order, *, covered=20, limit=5, groups=None):
    # A single candidate for a table, multiple children (e.g. "a1") per text parent.
    refs, children, pairs = {}, [], {}
    for key in order.split():
        doc = key[0]
        pairs[doc, "v"] = {"source_group": (groups or {}).get(doc, doc)}
        attrs = dict(document_id=doc, revision_id="v")
        refs.setdefault(key, SimpleNamespace(context_id=key, **attrs))
        table = doc == "t"
        children.append(
            SimpleNamespace(
                parent_id=None if table else key,
                chunk_id=key if table else f"c{len(children)}",
                **attrs,
            )
        )
    result = _source_rounds(tuple(refs.values()), tuple(children[:covered]), pairs, limit)
    return " ".join(r.context_id for r in result)


@pytest.mark.parametrize(
    ("order", "expected"),
    [
        ("", ""),
        ("a1 a1 a2 a2 a3 a4 a5 a6", "a1 a2 a3 a4 a5"),
        ("a1 a1 a2 a3 a4 a5 t1 b1 b2", "a1 t1 b1 a2 b2"),
        ("a1 a2 b1 b2 b3 c1 c2 d1", "a1 b1 c1 d1 a2"),
        ("a1 b1 c1 d1 e1 f1", "a1 b1 c1 d1 e1"),
        ("a1 a2 a3 a4 b1", "a1 b1 a2 a3 a4"),
    ],
)
def test_rank_stable_rounds_among_distinct_parents(order, expected):
    assert select(order) == expected


def test_sections_of_same_page_compete_as_one_source():
    order = "a1 b1 c1 d1 e1 f1 a2"
    assert select(order, groups={"a": "wiki", "b": "wiki", "d": "wiki"}) == "a1 c1 e1 f1 b1"


def test_uncovered_tail_never_leapfrogs_and_rrf_stays_unmodified():
    order = "a1 a1 a2 a3 b1 t1 c1 a2"
    assert select(order, covered=0) == "a1 a2 a3 b1 t1"
    assert select(order, covered=4) == "a1 a2 a3 b1 t1"
    assert select(order, covered=5) == "a1 b1 a2 a3 t1"
    assert select(order, limit=1) == "a1"
