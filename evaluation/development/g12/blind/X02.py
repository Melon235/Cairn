"""Render-aware minimax grouping with original chunk identity and v7 compatibility."""

import pytest
from atlasrag._canonical import canonical_sha256
from atlasrag.domain.ingestion.chunks import (
    ChunkType,
    TableSliceMode,
    derive_chunk_content_hash,
    derive_chunk_id,
    render_table_slice,
)
from atlasrag.domain.ingestion.elements import render_table_data
from atlasrag.domain.ingestion.failures import ChunkInputLimitError
from atlasrag.services.ingestion.chunking import (
    DEFAULT_CHUNKER_BEHAVIOR_VERSION,
    PINNED_DEFAULT_CHUNKING_PROFILE_FINGERPRINT,
    CanonicalChunker,
    ChunkingProfile,
    require_chunker_behavior_version_change,
)
from stage3 import test_table_chunking as fixtures


def _length(data, n):
    return len(render_table_data(data.model_copy(update={"rows": data.rows[:n]})))


def _run(data, limit, mode="balanced"):
    profile = ChunkingProfile(table_slice_max_chars=limit, table_partition=mode)
    source = fixtures.table_element(data, order=1)
    document = fixtures.document(
        (
            fixtures.text_element(0, "before"),
            source,
            fixtures.text_element(2, "after"),
        )
    )
    all_chunks = CanonicalChunker(profile).chunk(document)
    tables = [chunk for chunk in all_chunks if chunk.chunk_type is ChunkType.TABLE]
    cursor = 0
    for c in tables:
        item = c.table_slice
        assert item.row_start == cursor and item.row_end > cursor
        assert item.rows == data.rows[cursor : item.row_end]
        assert item.headers == data.headers and item.caption == data.caption
        assert item.source_anchor == data.source_anchor and item.sheet_name == data.sheet_name
        assert item.mode is (
            TableSliceMode.FULL if len(tables) == 1 else TableSliceMode.ROW_GROUP
        )
        assert item.source_element_id == c.provenance.source_element_id == source.element_id
        assert c.provenance.source_element_order == 1
        assert (c.provenance.row_start, c.provenance.row_end) == (cursor, item.row_end)
        assert c.raw_content == render_table_slice(item)
        assert len(c.raw_content) <= limit
        assert c.content_hash == derive_chunk_content_hash(c.raw_content)
        assert c.chunk_id == derive_chunk_id(
            document_id=document.document_id,
            revision_id=document.revision_id,
            chunk_type=ChunkType.TABLE,
            chunking_strategy=c.chunking_strategy,
            provenance=c.provenance,
            content_hash=c.content_hash,
        )
        cursor = item.row_end
    assert cursor == len(data.rows)
    text = [c for c in all_chunks if c.chunk_type is not ChunkType.TABLE]
    return tuple(c.table_slice.row_end for c in tables), text


def test_strict_modes_and_nondefault_greedy_keep_old_version_contract():
    for mode in (None, 1, True, b"greedy", "Balanced", " greedy", "balanced ", "default"):
        with pytest.raises(ValueError):
            ChunkingProfile(table_partition=mode)
    default = ChunkingProfile()
    assert default.table_partition == "greedy"
    assert DEFAULT_CHUNKER_BEHAVIOR_VERSION == "chunker-v7"
    assert PINNED_DEFAULT_CHUNKING_PROFILE_FINGERPRINT == (
        "46aba26b91b69ccd6ba414561b594b88f49df674077cf0ef8344b04039737fcc"
    )
    assert default.profile_fingerprint == PINNED_DEFAULT_CHUNKING_PROFILE_FINGERPRINT
    original = dict(
        profile_schema_version=1,
        parent_max_chars=421,
        child_max_chars=97,
        table_slice_max_chars=311,
        child_overlap_chars=0,
        inter_element_separator="\t",
    )
    implicit = ChunkingProfile(**original)
    explicit = ChunkingProfile(**original, table_partition="greedy")
    old_hash = canonical_sha256(
        {
            "algorithm_version": "lossless-structure-recursive-table-v7",
            "profile": original,
        }
    )
    assert implicit == explicit
    assert implicit.profile_fingerprint == explicit.profile_fingerprint == old_hash
    balanced = ChunkingProfile(**original, table_partition="balanced")
    assert balanced.profile_fingerprint != old_hash
    with pytest.raises(ValueError):
        require_chunker_behavior_version_change(
            previous_profile=implicit,
            previous_version="custom-table-1",
            current_profile=balanced,
            current_version="custom-table-1",
        )
    with pytest.raises(ValueError):
        require_chunker_behavior_version_change(
            previous_profile=default,
            previous_version="chunker-v7",
            current_profile=ChunkingProfile(table_partition="balanced"),
            current_version="chunker-v7",
        )


def test_variable_escape_costs_choose_lowest_maximum_not_fullest_first():
    # Rendered row increments including newline are 6,6,13,8,7,9,8,6,7.
    # A budget of 34 fits three groups. A maximum of 24 would require four.
    data = fixtures.table_data(
        headers=("A|\t",),
        caption="Summary\n备注",
        rows=tuple((s,) for s in ("a", "b", "||||", "q\\", "\t", "\n\n", "a\n", "中", "中文")),
    )
    limit = _length(data, 4) + 1
    greedy, old_text = _run(data, limit, "greedy")
    balanced, new_text = _run(data, limit)
    assert greedy == (4, 8, 9)
    assert balanced == (3, 6, 9)
    assert old_text == new_text


def test_tied_three_group_minima_choose_largest_end_at_every_position():
    data = fixtures.table_data(rows=tuple((f"{i:02d}", "same") for i in range(13)))
    limit = _length(data, 6)
    assert _run(data, limit, "greedy")[0] == (6, 12, 13)
    assert _run(data, limit)[0] == (5, 10, 13)
    assert _run(data, _length(data, 13))[0] == (13,)
    assert _run(data, _length(data, 13) - 1)[0] == (7, 13)


def test_single_escaped_row_at_limit_and_one_character_over():
    data = fixtures.table_data(rows=(("α", "x"), ("x" * 70, "|\n\t\\"), ("", "")))
    limit = len(render_table_data(data.model_copy(update={"rows": data.rows[1:2]})))
    assert _run(data, limit)[0] == (1, 2, 3)
    with pytest.raises(ChunkInputLimitError):
        _run(data, limit - 1)


def test_long_equal_width_rows_have_deterministic_minimax_cuts():
    data = fixtures.table_data(rows=tuple((f"{i:04d}", "v") for i in range(4097)), caption=None)
    assert _run(data, _length(data, 1024))[0] == (820, 1640, 2460, 3280, 4097)
