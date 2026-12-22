"""Independently corrupt one readiness fact at a time."""

from types import SimpleNamespace

import pytest
from atlasrag.config.fingerprint import pipeline_fingerprint
from atlasrag.domain.ingestion.source import derive_document_id, derive_revision_id
from atlasrag.repositories.postgres.records import FailedStage, IngestionStatus
from atlasrag.services.sync.models import ServingSafety, SyncOutcome, SyncResult
from benchmarks.ingestion.readiness_collector import collect_production_readiness
from stage4.candidate_fakes import config

PATHS = ("release/b.md", "a.txt")


def stage5(**kw):
    return SyncResult(
        **dict(
            dict(
                outcome=SyncOutcome.SUCCESS,
                serving_safety=ServingSafety.SAFE_TO_SERVE,
                checked_documents=2,
                verified_documents=2,
                ready_builds=2,
            ),
            **kw,
        )
    )


async def collect(*, override=None, result=None, expected=PATHS, declared=None):
    runtime = config()
    fingerprint = declared or pipeline_fingerprint(runtime)
    docs = []
    for path in PATHS:
        key = derive_document_id(path)
        docs.append(
            SimpleNamespace(
                relative_source_path=path,
                document_id=key,
                current_revision_id=derive_revision_id(key, "f" * 64, fingerprint),
                current_content_hash="f" * 64,
                current_pipeline_fingerprint=fingerprint,
                building_revision_id=None,
                failed_stage=None,
                ingestion_status=IngestionStatus.READY,
            )
        )
    vars(docs[-1]).update(override or {})

    class Documents:
        async def list(self):
            return docs

    class Unit:
        async def __aenter__(self):
            return SimpleNamespace(documents=Documents())

        async def __aexit__(self, *args):
            return None

    return await collect_production_readiness(
        Unit,
        runtime=runtime,
        sync_result=result or stage5(),
        expected_source_paths=expected,
        expected_pipeline_fingerprint=fingerprint,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [(), ("a.txt", "a.txt")])
async def test_unique_nonempty_paths(bad):
    with pytest.raises(ValueError):
        await collect(expected=bad)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("current_pipeline_fingerprint", None),
        ("current_revision_id", None),
        ("current_content_hash", None),
        ("ingestion_status", IngestionStatus.PARSED),
        ("failed_stage", FailedStage.PARSE),
        ("building_revision_id", "3" * 64),
        ("document_id", derive_document_id("other.md")),
        ("current_content_hash", "4" * 64),
    ],
)
async def test_inconsistent_record(field, value):
    evidence = await collect(override={field: value})
    assert not evidence.canonical_lineage_verified
    if field == "current_pipeline_fingerprint":
        assert not evidence.pipeline_fingerprint_compatible
    current = PATHS[:1] if field == "current_revision_id" else PATHS
    assert evidence.published_source_paths == tuple(sorted(current))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "field",
    [
        "failed_builds",
        "failed_deletions",
        "source_mutated_builds",
        "technical_build_failures",
        "verified_documents",
    ],
)
async def test_partial_success_is_not_certification(field):
    result = stage5(outcome=SyncOutcome.PARTIAL_SUCCESS, **{field: 1})
    evidence = await collect(result=result)
    assert evidence.serving_safety != "SAFE_TO_SERVE"
    assert not evidence.milvus_exact_set_verified
    assert evidence.stage5_verified_documents == result.verified_documents


@pytest.mark.parametrize("mode", ["success", "incomplete", "failed", "partial"])
def test_accounting_only_claims_known_outcomes(mode):
    from benchmarks.ingestion.accounting import ingestion_summary_from_sync_result

    kw = {
        "success": {},
        "partial": {"outcome": SyncOutcome.PARTIAL_SUCCESS, "source_mutated_builds": 1},
        "incomplete": {"ready_builds": 1},
        "failed": {
            "outcome": SyncOutcome.FAILED,
            "failed_builds": 1,
            "technical_build_failures": 2,
            "source_mutated_builds": 1,
            "ready_builds": 0,
        },
    }[mode]
    summary = ingestion_summary_from_sync_result(stage5(**kw), PATHS)
    assert summary.expected_count == 2
    if mode == "success":
        assert summary.complete and not summary.failure_reasons
        assert [(x.relative_source_path, x.outcome) for x in summary.records] == [
            (k, "READY") for k in sorted(PATHS)
        ]
    else:
        assert not summary.complete and not summary.records
        assert (
            tuple(summary.failure_reasons)
            == {
                "incomplete": ("INCOMPLETE_CORPUS",),
                "partial": ("SOURCE_MUTATIONS",),
                "failed": (
                    "BUSINESS_FAILURES",
                    "INCOMPLETE_CORPUS",
                    "SOURCE_MUTATIONS",
                    "TECHNICAL_FAILURES",
                ),
            }[mode]
        )


@pytest.mark.asyncio
async def test_expected_and_stored_can_match_while_runtime_differs():
    other = "a" * 64
    assert pipeline_fingerprint(config()) != other
    evidence = await collect(declared=other)
    assert not evidence.pipeline_fingerprint_compatible
