"""Dual-channel representation and its use by the indexing owner."""

import pytest
from atlasrag.domain.indexing import models
from atlasrag.domain.indexing.failures import RepresentationInputLimitError
from atlasrag.services.indexing.records import map_retrieval_record_to_milvus
from atlasrag.services.indexing.representation import (
    SUPPORTED_REPRESENTATION_VERSIONS,
    RepresentationBuilder,
    representation_profile_for_version,
)
from atlasrag.services.indexing.verification import CandidateVerificationAttempt
from pydantic import TypeAdapter, ValidationError
from stage4 import candidate_fakes as f
from stage4.indexing_fixtures import (
    TableSliceMode,
    render_table_slice,
    retrieval_record,
    table_chunk,
    text_chunks,
)

V = "representation-v3-bounded"


def build(chunk, cap=65535, version=V):
    return RepresentationBuilder(
        representation_profile_for_version(version),
        representation_version=version,
        max_text_bytes=cap,
    ).build(chunk)


def test_closed():
    cls = models.RepresentationProfileV3
    p = cls()
    assert p.model_dump() == dict(
        schema_version=1, strategy_name="bounded-dense-breadcrumb", representation_version=V
    )
    assert V in SUPPORTED_REPRESENTATION_VERSIONS and p == representation_profile_for_version(V)
    assert TypeAdapter(models.RepresentationProfile).validate_json(p.model_dump_json()) == p
    for kv in [
        {"schema_version": True},
        {"schema_version": 1.0},
        {"extra": "a"},
        {"representation_version": "v3"},
        {"strategy_name": "a"},
    ]:
        with pytest.raises(ValidationError):
            cls(**kv)
    with pytest.raises((ValidationError, AttributeError, TypeError)):
        p.strategy_name = "bad"
    with pytest.raises(ValueError):
        RepresentationBuilder(p, representation_version="representation-v1")
    with pytest.raises(ValueError):
        RepresentationBuilder(
            p.model_copy(update={"schema_version": False}), representation_version=V
        )


@pytest.mark.parametrize(
    "reserve,want",
    [
        (0, ""),
        (3, ""),
        (4, "深\n"),
        (9, "深\n"),
        (10, "节 > 深\n"),
        (13, "节 > 深\n"),
        (14, "a > 节 > 深\n"),
    ],
)
def test_tail(reserve, want):
    text = "  x😀\n"
    chunk = text_chunks(text)[1].model_copy(update={"section_path": ("a", "节", "深")})
    keep = chunk.model_dump_json()
    out = build(chunk, len(text.encode()) + reserve)
    assert out.dense_text == want + text and out.sparse_text == text
    assert (
        chunk.model_dump_json() == keep
        and out.structured_metadata.section_path == chunk.section_path
    )


def test_boundary():
    child = text_chunks("中文")[1].model_copy(update={"section_path": ("A", "非常长的末段")})
    assert build(child, 9).dense_text == "中文"
    with pytest.raises(RepresentationInputLimitError) as e:
        build(child, 5)
    assert (e.value.actual_bytes, e.value.max_bytes) == (6, 5)
    with pytest.raises(ValueError):
        build(text_chunks()[0])
    assert build(text_chunks("  ")[1]).dense_text == "Overview\n  "


@pytest.mark.parametrize(
    "path,expected",
    [
        (("Metrics",), "Metrics"),
        ((), "Metrics"),
        (("Doc", "Appendix"), "Doc > Appendix > Metrics"),
        (("Metrics", "Appendix"), "Metrics > Appendix > Metrics"),
    ],
)
@pytest.mark.parametrize("mode", list(TableSliceMode))
def test_table(path, expected, mode):
    c = table_chunk(mode).model_copy(update={"section_path": path})
    t = render_table_slice(c.table_slice)
    r = build(c)
    assert r.dense_text == expected + "\n" + t and r.sparse_text == t
    assert (
        r.structured_metadata.section_path == path
        and r.structured_metadata.provenance == c.provenance
    )
    assert r.structured_metadata.source_anchor == c.table_slice.source_anchor
    exact = build(c, len(t.encode()) + 8)
    assert exact.dense_text == "Metrics\n" + t
    record = retrieval_record(c).model_copy(
        update={"content": r.dense_text, "sparse_text": r.sparse_text}
    )
    row = map_retrieval_record_to_milvus(record)
    assert row.content == r.dense_text and row.sparse_text == t


def test_prior_capacity():
    c = table_chunk()
    t = render_table_slice(c.table_slice)
    expected = "Metrics\n" + t
    b = len(expected.encode())
    assert build(c, b, "representation-v2").dense_text == expected
    with pytest.raises(RepresentationInputLimitError) as info:
        build(c, b - 1, "representation-v2")
    assert info.value.actual_bytes == b and info.value.max_bytes == b - 1


@pytest.mark.asyncio
async def test_production_path(tmp_path, monkeypatch):
    cfg = f.config()
    newer = cfg.model_copy(
        update={"part_i": cfg.part_i.model_copy(update={"representation_version": V})}
    )
    assert f.pipeline_fingerprint(newer) != f.pipeline_fingerprint(cfg)
    monkeypatch.setattr(f, "config", lambda: newer)
    factory, c, config = f.candidate(tmp_path)
    emb = f.Embedding(factory, config)
    index = f.Index(factory, emb)
    attempt = CandidateVerificationAttempt(factory, c, config=config, index=index)
    await attempt.index(embedding=emb, clock=lambda: f.NOW, batch_size=2)
    await attempt.verify()
    async with factory() as unit:
        original = await attempt.consume_verified(unit, c)
        values = [
            build(chunk)
            for chunk in original.chunks
            if chunk.retrieval_role == f.RetrievalRole.RETRIEVABLE
        ]
        assert values and [(v.dense_text, v.sparse_text) for v in values] == [
            (z.content, z.sparse_text) for z in index.rows
        ]
