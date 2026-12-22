import itertools

import pytest
from atlasrag.domain.ingestion.elements import render_table_data
from atlasrag.services.ingestion.chunking import CanonicalChunker, ChunkingProfile
from stage3 import test_table_chunking as fx


def partition(table, limit, mode):
    chunks = CanonicalChunker(
        ChunkingProfile(table_slice_max_chars=limit, table_partition=mode)
    ).chunk(fx.document((fx.table_element(table),)))
    assert all(len(c.raw_content) <= limit for c in chunks)
    assert tuple(r for c in chunks for r in c.table_slice.rows) == table.rows
    return tuple(c.table_slice.row_end for c in chunks)


def span(table, i, j):
    return len(render_table_data(table.model_copy(update={"rows": table.rows[i:j]})))


def test_escaped_pipe_six_rows_uses_balanced_halves():
    data = fx.table_data(rows=tuple((str(i), "AA|B") for i in range(6)))
    limit = span(data, 0, 5)
    assert partition(data, limit, "balanced") == (3, 6)
    assert partition(data, limit, "greedy") == (5, 6)


def test_balanced_cap_inclusive():
    data = fx.table_data(rows=tuple((str(i), "foo") for i in range(6)))
    assert partition(data, span(data, 0, 3), "balanced") == (3, 6)
    assert partition(data, span(data, 0, 6), "balanced") == (6,)


@pytest.mark.parametrize("sizes", [(2, 1, 5, 3, 6), (1, 1, 1, 2, 3, 2), (1, 9, 4, 2, 2, 9)])
def test_small_tables_vs_exhaustive_optimum(sizes):
    data = fx.table_data(rows=tuple((str(i), "a" * s) for i, s in enumerate(sizes)))
    n = len(sizes)
    for limit in {
        span(data, 0, n) // 2 + 15,
        span(data, 0, 3),
        max(span(data, i, i + 1) for i in range(n)),
    }:
        candidates = []
        for count in range(n):
            for selected in itertools.combinations(range(1, n), count):
                ends = selected + (n,)
                peak = max(span(data, a, b) for a, b in zip((0,) + selected, ends, strict=True))
                if peak <= limit:
                    candidates.append((count, peak, tuple(-end for end in ends)))
        if candidates:
            assert partition(data, limit, "balanced") == tuple(-k for k in min(candidates)[2])


def test_fingerprint_distinguishes_custom_partition():
    assert (
        ChunkingProfile(table_partition="balanced").profile_fingerprint
        != ChunkingProfile(table_partition="greedy").profile_fingerprint
    )
