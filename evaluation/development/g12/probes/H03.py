"""Parent reads through real cache adapters, exact per-page validation."""

import sys
from pathlib import Path

import pytest

# The project's existing helper uses a stage-local absolute import.
sys.path.insert(0, str(Path(__file__).parent / "stage10"))
try:
    from stage10 import parent_cache_support as support
finally:
    sys.path.pop(0)

from atlasrag.domain.enums import EvidenceType
from atlasrag.domain.errors import CanonicalDataError
from atlasrag.services.local_evidence.parent_context import ParentContextService


def build(count):
    rig = support.build_parent_cache_rig()
    doc, ident, revision = support.build_stored_document(
        relative_source_path="docs/a.md", file_name="a.md", content_seed="one"
    )
    chunks = tuple(
        support.build_stored_text_parent(
            document_id=ident, revision_id=revision, content=f"entry {i}", order=i
        )
        for i in range(count)
    )
    rig.db.documents[ident] = doc
    rig.db.chunks[ident, revision] = chunks
    refs = tuple(support.ref_for(p, EvidenceType.TEXT_PARENT) for p in chunks)
    return rig, refs


@pytest.mark.asyncio
async def test_default_limit_applies_to_both_streams():
    rig, refs = build(65)
    first = await rig.service.expand(refs)
    assert [len(batch) for batch in rig.factory.list_by_ids_calls] == [64, 1]
    second = await rig.service.expand(refs)
    assert first == second and len(second) == 65
    assert [len(batch) for batch in rig.factory.batch_header_calls] == [64, 1]
    assert len(rig.factory.unit_of_works) == 2
    assert all(not active for _, active in rig.uow_active_during_redis)


@pytest.mark.asyncio
async def test_duplicate_tail_invalidates_prior_misses(monkeypatch):
    rig, refs = build(6)
    await rig.service.expand(refs[:1])
    rig.raw.set_calls = 0
    service = ParentContextService(
        rig.factory, cache=rig.provider, cache_enabled=True, read_batch_size=2
    )
    tracker = support.TrackedChunkRepository
    base = tracker.list_by_ids
    calls = []

    async def faulty(self, chunk_ids):
        calls.append(chunk_ids)
        seq = await base(self, chunk_ids)
        return seq + (seq[-1],) if len(calls) == 2 else seq

    monkeypatch.setattr(tracker, "list_by_ids", faulty)
    with pytest.raises(CanonicalDataError):
        await service.expand(refs)
    assert len(calls) == 2 and rig.raw.set_calls == 0


@pytest.mark.asyncio
async def test_header_with_extra_duplicate_is_not_a_hit(monkeypatch):
    rig, refs = build(3)
    await rig.service.expand(refs)
    tracker = support.BatchHeaderTrackedChunkRepository
    base = tracker.list_canonical_context_headers

    async def faulty(self, chunk_ids):
        seq = await base(self, chunk_ids)
        return seq + (seq[0],)

    monkeypatch.setattr(tracker, "list_canonical_context_headers", faulty)
    with pytest.raises(CanonicalDataError):
        await rig.service.expand(refs)
    assert len(rig.factory.list_by_ids_calls) == 1


def test_config_rejects_bool_without_opening_uow():
    with pytest.raises(ValueError):
        ParentContextService(None, read_batch_size=True)
