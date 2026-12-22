"""Compatibility, explicit gaps and bounded locator contracts for LESSON records."""

import pytest
from pydantic import ValidationError

from cairn.changes import ChangeRequest, CheckResult, LessonReview
from cairn.evidence import markdown
from cairn.models import Draft, MemoryRecord
from cairn.safety import digest, sha
from tests.contract.test_diagnosis import details
from tests.contract.test_models import record


def verification():
    return dict(
        invariants=["Retried work keeps its identity."],
        checks=[
            dict(
                check_id="retry",
                failure_mode="Duplicate batch",
                exercise="Submit the same ID twice.",
                expected="One batch is visible.",
                runner="pytest",
                test_source_id="tests",
            ),
            dict(
                check_id="restart",
                failure_mode="State lost at restart",
                exercise="Restart before replay.",
                expected="The original ID is retained.",
                gap="No restart test exists.",
            ),
        ],
    )


def planned():
    data = details()
    data["sources"][1]["symbol"] = "test_retry"
    data["diagnosis"]["verification"] = verification()
    return data


def test_old_diagnosis_and_capture_hashes_unchanged():
    # Byte digests captured before the G8 extension, at a267f1e.
    old = record(**details())
    assert old == MemoryRecord.parse(old.markdown())
    assert "verification" not in old.model_dump()["diagnosis"]
    assert (
        old.record_version == "96513f60b284bfc0a128310e3339339dad471fdd7904f5cbd32bdace44fde11e"
    )
    assert (
        sha(old.markdown())
        == "2359c51334aec18f79c6aa582986e9c20009d7837c3ab074a96600c3629ef50b"
    )
    assert (
        sha(markdown(old)) == "94b51b5ff29d6f580e5089da29f5230cd11d5e8298df5a706c1f5678a8166c15"
    )
    req = ChangeRequest.model_validate(
        dict(
            project_id="shop",
            workspace_id="dev",
            change_id="old",
            idempotency_key="old",
            expected_memory_revision="b" * 40,
            code_snapshot=dict(
                head_commit="1" * 40,
                dirty_patch_sha256=None,
                untracked_manifest_sha256=None,
                captured_at="2026-12-01T00:00:00+00:00",
                validation_state="source_checked",
            ),
            summary="old",
            operations=[
                dict(op="create", record=old.model_dump(include=set(Draft.model_fields)))
            ],
        )
    )
    assert "lesson_reviews" not in req.model_dump()
    assert digest(req) == "5c073be0cc10beb61c4ccd661ae86e19413769a549fe7499401b143383c7aa7a"


def test_plan_is_versioned_in_full_but_search_contains_no_execution_metadata():
    data = planned()
    current = record(**data)
    assert MemoryRecord.parse(current.markdown()) == current
    plan = data["diagnosis"]["verification"]
    exported = markdown(current).decode()
    assert plan["invariants"][0] in exported
    for check in plan["checks"]:
        for field in ("failure_mode", "exercise", "expected", "gap"):
            if field in check:
                assert check[field] in exported
    assert "pytest" not in exported and "test_import.py" not in exported
    plan["checks"][0]["expected"] = "One ID across sessions."
    assert record(**data).record_version != current.record_version
    assert markdown(record(**data)) != markdown(current)


@pytest.mark.parametrize(
    "change",
    [
        {"test_source_id": "unknown"},
        {"test_source_id": "impl"},
        {"runner": None},
        {"test_source_id": None},
        {"runner": "sh"},
        {"command": "anything"},
        {"passed": True},
        {"expected": " "},
        {"exercise": ""},
        {"gap": "Cannot locate test"},
        {"failure_mode": "a" * 257},
        {"check_id": "restart"},
        {"check_id": "../retry"},
        {"status": "PASSED"},
        {"trusted_run_verified": True},
    ],
)
def test_rejects_ambiguous_or_unbounded_check(change):
    data = planned()
    data["diagnosis"]["verification"]["checks"][0].update(change)
    with pytest.raises(ValidationError):
        record(**data)


@pytest.mark.parametrize(
    "problem",
    [
        "missing_symbol",
        "no_primary",
        "gap_only",
        "no_checks",
        "too_many",
        "no_invariant",
        "long",
        "no_gap",
        "no_trigger",
    ],
)
def test_plan_requires_a_grounded_primary_check_and_trigger(problem):
    data = planned()
    plan = data["diagnosis"]["verification"]
    if problem == "missing_symbol":
        data["sources"][1].pop("symbol")
    elif problem == "no_primary":
        data["sources"].append(dict(data["sources"][1], source_id="other"))
        plan["checks"][0]["test_source_id"] = "other"
    elif problem == "gap_only":
        plan["checks"].pop(0)
    elif problem == "no_gap":
        plan["checks"][1].pop("gap")
    elif problem == "no_checks":
        plan["checks"].clear()
    elif problem == "too_many":
        plan["checks"] = [dict(plan["checks"][0], check_id=f"x{i}") for i in range(9)]
    elif problem == "no_invariant":
        plan["invariants"] = []
    elif problem == "long":
        plan["invariants"] = ["limit"] * 7
    else:
        data["conditions"] = []
    with pytest.raises(ValidationError):
        record(**data)


@pytest.mark.parametrize(
    "fields",
    [
        {"status": "PASSED"},
        {"status": "FAILED"},
        {"status": "BLOCKED", "evidence_id": "tests"},
        {"status": "trusted_run_verified"},
        {"status": "NOT_APPLICABLE", "note": " "},
        {"status": "NOT_RUN", "approved": True},
    ],
)
def test_check_result_is_a_report_only(fields):
    with pytest.raises(ValidationError):
        CheckResult.model_validate({"check_id": "retry", "note": "reason", **fields})


def test_cannot_repeat_or_omit_identity_in_a_review():
    row = dict(check_id="retry", status="BLOCKED", note="No fixture.")
    with pytest.raises(ValidationError):
        LessonReview.model_validate(
            dict(memory_id="x", record_version="e" * 64, results=[row, row])
        )
    with pytest.raises(ValidationError):
        LessonReview.model_validate(dict(memory_id="x", results=[row]))
