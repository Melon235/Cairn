"""Reconcile item-level build facts, sync counters, and readiness snapshots."""

from dataclasses import replace

import pytest
from atlasrag.domain.ingestion.source import derive_document_id, derive_revision_id
from atlasrag.services.sync.models import SyncResult
from benchmarks.ingestion.accounting import IngestionAccounting as Book
from benchmarks.ingestion.readiness import (
    CorpusReadinessGate,
    ProductionReadinessEvidence,
    ReadinessStatus,
)
from benchmarks.ingestion.runner import IngestionRecord, IngestionSummary

A = "a.md"
B = "b.md"
S = (A, B)


def row(p, token="a"):
    doc = derive_document_id(p)
    return IngestionRecord(p, "READY", doc, derive_revision_id(doc, token * 64, "b" * 64))


def book(rows=None, same=(B,), verified=S, expected=S, sync=None):
    return Book.from_actual(
        (row(A),) if rows is None else rows,
        sync_result=sync,
        unchanged_source_paths=same,
        verified_published_paths=verified,
        expected_source_paths=expected,
    )


def evidence():
    return ProductionReadinessEvidence(
        True, True, "SAFE_TO_SERVE", S, True, 2, "stamp", "exec", "digest", "snap"
    )


def gate(ledger, records, count=2, ev=None):
    return CorpusReadinessGate().assess(
        IngestionSummary(records, count, True, ()),
        ev or evidence(),
        expected_source_paths=S,
        accounting=ledger,
    )


def test_gap():
    no = book((), same=S, verified=(A, "c.md"))
    assert not no.complete and no.build_observations == ()
    assert no.issues == ("PUBLISHED_MISMATCH",)
    mixed = book((), same=(), verified=(A, "c.md"))
    assert mixed.issues == ("COVERAGE_MISMATCH", "PUBLISHED_MISMATCH")


@pytest.mark.parametrize(
    "kwargs,reason",
    [
        (dict(rows=()), "COVERAGE_MISMATCH"),
        (dict(same=S), "COVERAGE_MISMATCH"),
        (dict(verified=(A, A, B)), "INVALID_PATHS"),
        (dict(expected=(A, A, B)), "INVALID_PATHS"),
        (dict(same=(B, B)), "INVALID_PATHS"),
        (dict(rows=(row(A), row(A))), "INVALID_PATHS"),
        (dict(rows=(replace(row(A), revision_id="bad"),)), "IDENTITY_MISMATCH"),
        (dict(rows=(replace(row(A), document_id=row(B).document_id),)), "IDENTITY_MISMATCH"),
        (dict(rows=(replace(row(A), failure_reason="retry"),)), "BUILD_FAILED"),
        (dict(rows=(IngestionRecord(A, "FAILED"),)), "BUILD_FAILED"),
    ],
)
def test_single(kwargs, reason):
    result = book(**kwargs)
    assert not result.complete and result.issues == (reason,)


def test_bad_set():
    result = book(
        (IngestionRecord(A, "READY"), IngestionRecord(A, "FAILED")), same=(A,), verified=("  ",)
    )
    assert result.issues == (
        "BUILD_FAILED",
        "COVERAGE_MISMATCH",
        "IDENTITY_MISMATCH",
        "INVALID_PATHS",
        "PUBLISHED_MISMATCH",
    )
    assert not book((), same=(), verified=(), expected=()).complete


@pytest.mark.parametrize(
    "delta,reasons",
    [
        ({}, ()),
        ({"ready_builds": 2}, ("SYNC_COUNTS",)),
        ({"planned_builds": 0}, ("SYNC_COUNTS",)),
        ({"verified_documents": 1}, ("SYNC_COUNTS",)),
        ({"planned_deletions": 1}, ("SYNC_COUNTS",)),
        ({"serving_safety": "UNSAFE_TO_SERVE"}, ("SYNC_UNHEALTHY",)),
        ({"outcome": "PARTIAL_SUCCESS", "failed_builds": 1}, ("SYNC_UNHEALTHY",)),
        (
            {"outcome": "FAILED", "failed_deletions": 1, "planned_deletions": 1},
            ("SYNC_COUNTS", "SYNC_UNHEALTHY"),
        ),
    ],
)
def test_counts(delta, reasons):
    raw = dict(
        outcome="SUCCESS",
        serving_safety="SAFE_TO_SERVE",
        ready_builds=1,
        planned_builds=1,
        verified_documents=2,
    )
    ledger = book(sync=SyncResult(**{**raw, **delta}))
    assert ledger.issues == reasons and ledger.complete == (not reasons)


def test_noop():
    a = Book.from_actual(
        (), expected_source_paths=S, verified_published_paths=S[::-1], unchanged_source_paths=S
    )
    assert a.complete and a.build_observations == ()
    res = gate(a, ())
    assert res.status is ReadinessStatus.READY and res.reasons == ()
    assert gate(a, (), 1).status is ReadinessStatus.NOT_READY


def test_binding():
    a = book((row(A), row(B)), same=())
    res = gate(a, (row(B), row(A)))
    assert res.status is ReadinessStatus.READY
    for rows in [(row(A), row(A)), (row(A, "b"), row(B))]:
        res = gate(a, rows)
        assert res.status is ReadinessStatus.PARTIAL and res.reasons == ("ACCOUNTING_MISMATCH",)
    wrong = gate(
        book(verified=(A,)), (row(A),), ev=replace(evidence(), canonical_lineage_verified=False)
    )
    assert wrong.reasons == (
        "ACCOUNTING_MISMATCH",
        "CANONICAL_LINEAGE_UNVERIFIED",
        "PUBLISHED_MISMATCH",
    )


def test_non_string_path():
    a = book(expected=(A, B, ["invalid"]))
    assert a.issues == ("INVALID_PATHS",)
    assert gate(a, (row(A),)).reasons == ("ACCOUNTING_MISMATCH", "INVALID_PATHS")
    b = book(rows=(IngestionRecord(None, "READY"),))
    assert b.issues == ("COVERAGE_MISMATCH", "IDENTITY_MISMATCH", "INVALID_PATHS")
