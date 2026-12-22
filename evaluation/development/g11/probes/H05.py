"""Byte limits through build, candidate and verification owners."""

import pytest
from atlasrag.domain.errors import ConfigurationError, InvariantViolationError
from atlasrag.domain.indexing.failures import RepresentationInputLimitError
from atlasrag.repositories.postgres.records import FailedStage
from atlasrag.services.indexing.build import (
    BuildBusinessFailure,
    BuildResources,
    DocumentBuildServices,
)
from atlasrag.services.indexing.candidate import index_candidate
from atlasrag.services.indexing.verification import CandidateVerificationAttempt
from stage4 import candidate_fakes as f

pytestmark = pytest.mark.asyncio


def setup(root, text=None):
    factory, c, cfg = f.candidate(root)
    if text is not None:
        doc = f._document(c, text)
        profile = f.ChunkingProfile(parent_max_chars=100, child_max_chars=10)
        chunks = f.build_chunks(doc, profile=profile)
        scope = (c.document_id, c.revision_id)
        factory.database.documents[c.document_id] = f._stored_document(
            c, status=f.IngestionStatus.CHUNKED, current=True, building_document=doc
        )
        factory.database.elements[scope] = f.map_elements_to_stored(
            doc.elements, created_at=f.NOW
        )
        factory.database.chunks[scope] = f.map_chunks_to_stored(
            chunks,
            chunker_behavior_version=cfg.part_i.chunker_behavior_version,
            profile_fingerprint=profile.profile_fingerprint,
            created_at=f.NOW,
        )
    e = f.Embedding(factory, cfg)
    i = f.Index(factory, e)
    return factory, c, dict(config=cfg, embedding=e, index=i, clock=lambda: f.NOW, batch_size=9)


async def test_original_return(tmp_path):
    factory, c, k = setup(tmp_path)
    from atlasrag.services.indexing.canonical import load_canonical_candidate

    async with factory() as unit:
        expected = await load_canonical_candidate(
            unit,
            c,
            expected_chunker_behavior_version=k["config"].part_i.chunker_behavior_version,
        )
    cursor = len(factory.calls)
    check = await index_candidate(factory, c, **k)
    assert check == expected
    for name in ["elements.list_for_revision", "chunks.list_for_revision"]:
        assert factory.calls[cursor:].count(name) == 1
    assert check.context == c and len(check.chunks) == 11
    assert check.stored_document.ingestion_status == f.IngestionStatus.CHUNKED
    assert k["index"].events[-1] == "visible"


@pytest.mark.parametrize(
    "cap,size,expected",
    [
        (20, 7, [2] * 5),
        (39, 5, [3, 3, 3, 1]),
        (90, 4, [4, 4, 2]),
        (100, 10, [10]),
        (None, 7, [7, 3]),
    ],
)
async def test_groups(tmp_path, cap, size, expected):
    factory, c, k = setup(tmp_path)
    k["batch_size"] = size
    out = await index_candidate(factory, c, max_batch_bytes=cap, **k)
    assert out.context == c and k["index"].events[-1] == "visible"
    assert [len(b) for b in k["embedding"].inputs] == expected
    assert len(k["index"].rows) == 10


@pytest.mark.parametrize("cap", [0, -1, False, True, 5.0, "2"])
async def test_limit_type(tmp_path, cap):
    factory, c, k = setup(tmp_path)
    k["clock"] = lambda: pytest.fail("called before config validation")
    with pytest.raises(ConfigurationError):
        await index_candidate(factory, c, max_batch_bytes=cap, **k)
    assert not factory.unit_of_works and not k["index"].events


async def test_variable_width(tmp_path):
    text = "abcdefghij" + "测" * 10 + "0123456789" + "🍓" * 10
    factory, c, k = setup(tmp_path, text)
    await index_candidate(factory, c, max_batch_bytes=40, **k)
    assert k["embedding"].inputs == [(text[:10], text[10:20]), (text[20:30],), (text[30:],)]


async def test_late_overflow(tmp_path):
    factory, c, k = setup(tmp_path, "0123456789" * 3 + "册" * 10)
    with pytest.raises(RepresentationInputLimitError) as info:
        await index_candidate(factory, c, max_batch_bytes=25, **k)
    assert info.value.actual_bytes == 30 and info.value.max_bytes == 25
    assert not factory.commit_count and not k["index"].events and not k["embedding"].inputs
    assert (
        factory.database.documents[c.document_id].ingestion_status == f.IngestionStatus.CHUNKED
    )


async def test_proof(tmp_path):
    factory, c, k = setup(tmp_path)
    attempt = CandidateVerificationAttempt(factory, c, config=k["config"], index=k["index"])
    await attempt.index(
        embedding=k["embedding"], clock=k["clock"], batch_size=5, max_batch_bytes=20
    )
    assert len(k["embedding"].inputs) == 5
    await attempt.verify()
    with pytest.raises(RepresentationInputLimitError):
        await attempt.index(embedding=k["embedding"], clock=k["clock"], max_batch_bytes=9)
    async with factory() as unit:
        with pytest.raises(InvariantViolationError):
            await attempt.consume_verified(unit, c)


@pytest.mark.parametrize("budget", [9, 20])
async def test_build(tmp_path, budget):
    factory, c, k = setup(tmp_path)

    async def checkpoint():
        pass

    r = BuildResources(
        config=k["config"],
        uow_factory=factory,
        embedding=k["embedding"],
        index=k["index"],
        clock=k["clock"],
        parsers=None,
        index_batch_size=5,
        max_batch_bytes=budget,
    )
    service = DocumentBuildServices(r, c, checkpoint=checkpoint)
    if budget < 10:
        with pytest.raises(BuildBusinessFailure) as err:
            await service.index_candidate()
        assert err.value.stage == FailedStage.REPRESENTATION
    else:
        await service.index_candidate()
        assert len(k["embedding"].inputs) == 5
        await service.verify_candidate()
