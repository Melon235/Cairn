import pytest
from pydantic import ValidationError

from cairn.changes import ChangeRequest, Operation


@pytest.mark.parametrize(
    "operation",
    [
        {"op": "create"},
        {"op": "delete"},
        {"op": "deprecate_proposal", "target_id": "x"},
        {"op": "create", "record": {}, "accepted": True},
        {"op": "revise", "expected_record_version": "e" * 64},
        {"op": "patch", "path": "policy.json"},
    ],
)
def test_operation_shape(operation):
    with pytest.raises(ValidationError):
        Operation.model_validate(operation)


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"approved_by": "owner", "noop_reason": "x"},
        {"role": "admin", "noop_reason": "x"},
        {"noop_reason": " ", "operations": []},
        {"noop_reason": "x", "accepted": True},
    ],
)
def test_change_has_one_effect_and_no_client_privilege(extra):
    with pytest.raises(ValidationError):
        ChangeRequest.model_validate(
            dict(
                project_id="p",
                workspace_id="w",
                change_id="c",
                idempotency_key="k",
                expected_memory_revision="a" * 40,
                code_snapshot=dict(
                    head_commit="a" * 40,
                    dirty_patch_sha256=None,
                    untracked_manifest_sha256=None,
                    validation_state="source_checked",
                    captured_at="2026-12-01T00:00:00+00:00",
                ),
                summary="x",
                **extra,
            )
        )
