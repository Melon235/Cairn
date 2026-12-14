import pytest

from cairn.errors import CairnError
from cairn.models import MemoryRecord, Scope
from cairn.relations import RelationFilter, validate_relations
from cairn.scopes import compatible


def edge(target, kind="supersedes", ids=("src",)):
    return dict(type=kind, target_id=target, source_ids=ids)


def record(
    mid,
    *relations,
    state="accepted",
    workspace="dev",
    scope=None,
    kind="BUSINESS_RULE",
    source="design_document",
):
    return MemoryRecord.model_validate(
        dict(
            kind=kind,
            title="Retry",
            body="Reuse the same batch id.",
            sources=[
                dict(
                    repo="shop",
                    path="design.md",
                    source_id="src",
                    kind=source,
                    code_commit="1" * 40,
                    content_sha256="a" * 64,
                )
            ],
            lifecycle=state,
            validation_state="source_checked",
            applicability=dict(channel="workspace", workspace_id=workspace),
            change_id="c1",
            author="operator",
            created_at="2026-01-01T12:00:00+00:00",
            code_commit="1" * 40,
            memory_id=mid,
            scope=scope or {},
            relations=relations,
        )
    )


@pytest.mark.parametrize(
    "link",
    [
        edge("missing", "applies_to"),
        edge("a", "applies_to"),
        edge("b", "implemented_by"),
        edge("b", "verified_by"),
        edge("b", "applies_to", ("src", "src")),
        edge("b"),
    ],
)
def test_bad_target_or_lifecycle(link):
    with pytest.raises(CairnError):
        validate_relations({"a": record("a", link), "b": record("b")})


@pytest.mark.parametrize("kind", ["verified_by", "justified_by"])
def test_test_source_required_and_fact_not_a_decision(kind):
    with pytest.raises(CairnError):
        validate_relations(
            {"a": record("a", edge("b", kind)), "b": record("b", kind="IMPLEMENTATION_FACT")}
        )
    validate_relations(
        {
            "a": record("a", edge("b", "verified_by"), source="test"),
            "b": record("b", kind="IMPLEMENTATION_FACT"),
        }
    )


def test_duplicate_and_cross_workspace_edges():
    link = edge("b", "applies_to")
    with pytest.raises(CairnError, match="INVALID_REQUEST"):
        validate_relations({"a": record("a", link, link), "b": record("b")})
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        validate_relations({"a": record("a", link), "b": record("b", workspace="other")})


@pytest.mark.parametrize(
    ("a", "b", "allowed"),
    [
        ({}, {"modules": ["settlement"]}, True),
        ({"concepts": ["order"]}, {"concepts": ["refund"]}, False),
        ({"paths": ["a/**"]}, {"paths": ["a/x/*.py"]}, True),
        ({"paths": ["a/**/x.py"]}, {"paths": ["a/y/x.py"]}, True),
        ({"paths": ["a/**"]}, {"paths": ["ab/x.py"]}, False),
        ({"modules": ["a"], "concepts": ["id"]}, {"modules": ["b"], "concepts": ["id"]}, True),
    ],
)
def test_scope_has_an_overlap_witness(a, b, allowed):
    assert compatible(Scope(**a), Scope(**b)) is allowed
    assert compatible(Scope(**b), Scope(**a)) is allowed


def test_full_lifecycle_is_unambiguous_and_bounded(monkeypatch):
    a = record("a", state="superseded")
    b = record("b", edge("a"), state="superseded")
    c = record("c", edge("b"))
    validate_relations({"c": c, "b": b, "a": a})
    for records in (
        {"a": a},
        {"a": a, "b": b, "c": c, "d": record("d", edge("b"))},
        {"a": record("a", edge("b"), state="superseded"), "b": b},
        {"a": a, "b": record("b", edge("a"), kind="DOMAIN_CONCEPT")},
        {"a": a, "b": record("b", edge("a"), edge("c")), "c": record("c", state="superseded")},
    ):
        with pytest.raises(CairnError):
            validate_relations(records)
    monkeypatch.setattr("cairn.relations.MAX_CHAIN", 1)
    for records in ({"a": a, "b": b, "c": c}, {"c": c, "b": b, "a": a}):
        with pytest.raises(CairnError, match="LIFECYCLE_CONFLICT"):
            validate_relations(records)


def test_supersession_does_not_offer_historical_results():
    with pytest.raises(ValueError):
        RelationFilter(anchor_id="a", edge="supersedes", direction="outgoing")


@pytest.mark.parametrize("field", ["modules", "concepts", "paths"])
def test_scope_dimensions_have_a_finite_size(field):
    from cairn.changes import Operation
    from cairn.models import Draft

    legacy = record("a", scope={field: [f"x{i}" for i in range(513)]})
    assert MemoryRecord.parse(legacy.markdown()).record_version == legacy.record_version
    with pytest.raises(ValueError):
        Operation(op="create", record=legacy.model_dump(include=set(Draft.model_fields)))


def test_large_path_sets_require_an_explicit_witness(monkeypatch):
    def fail(*args):
        pytest.fail("must not enter the quadratic path matcher")

    monkeypatch.setattr("cairn.scopes.path_matches", fail)
    a = Scope(paths=[f"aa/{i}" for i in range(128)])
    b = Scope(paths=[f"bb/{i}" for i in range(128)])
    assert not compatible(a, b)
    common = Scope(paths=[*b.paths[:-1], a.paths[-1]])
    assert compatible(a, common)
