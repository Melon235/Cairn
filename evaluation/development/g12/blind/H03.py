"""Independent header and body streams over real canonical chunks."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from atlasrag.domain.enums import EvidenceType
from atlasrag.domain.errors import CanonicalDataError
from atlasrag.domain.evidence import EvidenceRef, LocalProvenance
from atlasrag.domain.ingestion.chunks import ChunkType
from atlasrag.providers.cache.models import CachedParentContext
from atlasrag.repositories.postgres.chunks import CanonicalChunkHeader
from atlasrag.repositories.postgres.records import IngestionStatus, StoredDocument
from atlasrag.services.ingestion.chunking import ChunkingProfile, build_chunks
from atlasrag.services.ingestion.mapping import map_chunk_to_stored
from atlasrag.services.local_evidence.parent_context import ParentContextService
from stage3 import test_table_chunking as tables


class _Reads:
    def __init__(self, count=9):
        elements = tuple(
            tables.table_element(tables.table_data(), order=i)
            if i == 2
            else tables.text_element(i, f"item-{i:03d}")
            for i in range(count)
        )
        profile = ChunkingProfile(parent_max_chars=8, child_max_chars=8)
        doc = tables.document(elements)
        now = datetime.now(UTC)
        self.document = StoredDocument(
            document_id=doc.document_id,
            current_revision_id=doc.revision_id,
            file_name=doc.source.file_name,
            relative_source_path=doc.source.relative_source_path,
            source_type=doc.source.source_type,
            observed_content_hash="1" * 64,
            current_content_hash="1" * 64,
            current_pipeline_fingerprint="2" * 64,
            ingestion_status=IngestionStatus.READY,
            created_at=now,
            updated_at=now,
        )
        self.chunks = [
            map_chunk_to_stored(
                c,
                chunker_behavior_version="batch-test",
                profile_fingerprint=profile.profile_fingerprint,
                created_at=now,
            )
            for c in build_chunks(doc, profile)
            if c.chunk_type is not ChunkType.TEXT_CHILD
        ]
        self.refs = tuple(
            EvidenceRef(
                document_id=c.document_id,
                revision_id=c.revision_id,
                evidence_type=EvidenceType(c.chunk_type.value),
                context_id=c.chunk_id,
            )
            for c in self.chunks
        )
        self.index = {c.chunk_id: i for i, c in enumerate(self.chunks)}
        self.headers, self.bodies, self.gets, self.puts = [], [], [], []
        self.hits, self.partial = set(), set()
        self.opens = self.docs = 0
        self.active = False
        self.exit_error = None
        self.modify = lambda phase, ids, result: result

    def service(self, **kwargs):
        return ParentContextService(
            self.unit, cache=self, cache_enabled=True, cache_ttl_seconds=731, **kwargs
        )

    @asynccontextmanager
    async def unit(self):
        assert not self.active
        self.active = True
        self.opens += 1
        try:
            yield SimpleNamespace(documents=self, chunks=self)
            if self.exit_error:
                raise self.exit_error
        finally:
            self.active = False

    async def get_by_id(self, document_id):
        assert self.active and document_id == self.document.document_id
        self.docs += 1
        return self.document

    async def get_parent(self, revision_id, parent_id):
        assert not self.active and not self.opens
        i = self.index[parent_id]
        self.gets.append(i)
        if i in self.hits:
            return CachedParentContext(
                **self.refs[i].model_dump(),
                content=f"cached-{i}",
                provenance=LocalProvenance(
                    file_name="stale.md", relative_source_path="stale.md"
                ),
            )

    async def put_parent(self, payload, *, ttl_seconds):
        assert not self.active and self.opens == 1
        self.puts.append((self.index[payload.context_id], ttl_seconds))

    def header(self, i):
        chunk = self.chunks[i]
        fields = {key: getattr(chunk, key) for key in CanonicalChunkHeader.model_fields}
        if i in self.partial:
            fields["strategy_metadata"] = None
        return CanonicalChunkHeader(**fields)

    async def list_canonical_context_headers(self, chunk_ids):
        assert self.active and not self.bodies
        ids = tuple(self.index[c] for c in chunk_ids)
        self.headers.append(ids)
        return self.modify("header", ids, tuple(self.header(i) for i in reversed(ids)))

    async def get_canonical_context_header(self, document_id, revision_id, chunk_id):
        assert self.active and not self.bodies
        assert (document_id, revision_id) == (
            self.document.document_id,
            self.document.current_revision_id,
        )
        i = self.index[chunk_id]
        self.headers.append((i,))
        return self.header(i)

    async def list_by_ids(self, chunk_ids):
        assert self.active
        ids = tuple(self.index[c] for c in chunk_ids)
        self.bodies.append(ids)
        return self.modify("body", ids, tuple(self.chunks[i] for i in reversed(ids)))


def test_strict_batch_bounds_exclude_int_subclasses_and_positional_values():
    class Size(int):
        pass

    for size in (Size(2), True, 0, 513, 1.0, "2", None):
        with pytest.raises(ValueError):
            ParentContextService(None, read_batch_size=size)
    for size in (1, 512):
        ParentContextService(None, read_batch_size=size)
    with pytest.raises(TypeError):
        ParentContextService(None, 2)


@pytest.mark.asyncio
async def test_reordered_mixed_reads_repack_partial_hits_without_backfilling_them():
    for legacy in (False, True):
        rig = _Reads()
        rig.hits = {0, 3, 4, 6, 8}
        rig.partial = {3, 6}
        if legacy:
            rig.list_canonical_context_headers = None
        order = (8, 3, 5, 2, 1, 6, 4, 7, 0)
        refs = tuple(rig.refs[i] for i in order)
        result = await asyncio.wait_for(rig.service(read_batch_size=2).expand(refs), 5)
        assert rig.opens == rig.docs == 1 and not rig.active
        assert rig.gets == [i for i in order if i != 2]
        expected = [(8,), (3,), (6,), (4,), (0,)] if legacy else [(8, 3), (6, 4), (0,)]
        assert rig.headers == expected
        assert rig.bodies == [(3, 5), (2, 1), (6, 7)]
        assert rig.puts == [(5, 731), (1, 731), (7, 731)]
        assert [item.context_id for item in result] == [ref.context_id for ref in refs]
        assert [item.content for item in result] == [
            f"cached-{i}" if i in {8, 4, 0} else rig.chunks[i].content for i in order
        ]
        assert all(item.provenance.file_name == "report.xlsx" for item in result)
        assert result[3].provenance.source_anchor == tables.ANCHOR


@pytest.mark.asyncio
async def test_same_record_twice_or_foreign_batch_record_stops_at_offending_page():
    for phase in ("body", "header"):
        for fault in ("duplicate", "foreign", "extra", "missing"):
            rig = _Reads()
            if phase == "header":
                rig.hits = {0, 1, 3, 4, 5, 6, 7, 8}

            def modify(kind, ids, rows, phase=phase, rig=rig, fault=fault):
                if kind != phase or ids[0] not in (2, 3):
                    return rows
                later = rig.header(8) if phase == "header" else rig.chunks[8]
                return {
                    "duplicate": rows + rows[:1],
                    "foreign": rows[:1] + (later,),
                    "extra": rows + (later,),
                    "missing": rows[:1],
                }[fault]

            rig.modify = modify
            with pytest.raises(CanonicalDataError):
                await asyncio.wait_for(rig.service(read_batch_size=2).expand(rig.refs), 5)
            if phase == "header":
                assert rig.headers == [(0, 1), (3, 4)] and not rig.bodies
            else:
                assert rig.bodies == [(0, 1), (2, 3)]
            assert not rig.active and not rig.puts


@pytest.mark.asyncio
async def test_table_provenance_checked_before_requesting_the_next_batch():
    rig = _Reads()
    rig.chunks[2] = rig.chunks[2].model_copy(update={"sheet_name": "Other"})
    with pytest.raises(CanonicalDataError):
        await asyncio.wait_for(rig.service(read_batch_size=2).expand(rig.refs), 5)
    assert rig.bodies == [(0, 1), (2, 3)]
    assert not rig.puts and not rig.active


@pytest.mark.asyncio
async def test_no_writes_when_successful_reads_are_followed_by_cancelled_exit():
    rig = _Reads(65)
    rig.exit_error = asyncio.CancelledError("unit exit")
    service = rig.service()
    assert await asyncio.wait_for(service.expand(()), 5) == ()
    assert not rig.opens and not rig.gets
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(service.expand(rig.refs), 5)
    assert rig.bodies == [tuple(range(64)), (64,)]
    assert rig.opens == rig.docs == 1
    assert not rig.puts and not rig.active
