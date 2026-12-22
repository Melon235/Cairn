"""Local planning advice from host-observed tests. Never runs or certifies tests."""

from pathlib import Path
from typing import Literal, Self

from pydantic import Field, StrictBool, StrictInt, model_validator

from .binding import Binding
from .code import snapshot
from .errors import require
from .models import (
    CodeSnapshot,
    Commit,
    Digest,
    Id,
    Label,
    Model,
    RelativePath,
    WorkspaceBinding,
)
from .safety import MAX_FILE, safe_path, sha


class CheckScope(Model):
    project_id: Id
    workspace_id: Id
    code_fingerprint: Digest
    runtime_fingerprint: Digest


class TestLocator(Model):
    runner: Literal["pytest", "node_test", "unittest"]
    path: RelativePath
    symbol: Label
    content_sha256: Digest


class CheckTarget(Model):
    # Unique within the request. The host maps this back to a versioned check.
    key: Id
    test: TestLocator
    expected_cases: tuple[Digest, ...] = Field(default=(), max_length=512)
    require_fresh: StrictBool = False

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if len(set(self.expected_cases)) != len(self.expected_cases):
            raise ValueError("duplicate test identity")
        return self


class CaseOutcome(Model):
    case: Digest
    status: Literal["passed", "failed", "skipped", "error", "unknown"]


class CheckObservation(Model):
    scope: CheckScope
    test: TestLocator
    origin: Literal["handoff", "session"]
    evidence_sha256: Digest
    exit_code: StrictInt
    outcomes: tuple[CaseOutcome, ...] = Field(max_length=512)


class CheckPlanningRequest(Model):
    scope: CheckScope
    targets: tuple[CheckTarget, ...] = Field(min_length=1, max_length=64)
    # Host order, oldest first. Include failures and incomplete attempts.
    observations: tuple[CheckObservation, ...] = Field(default=(), max_length=512)

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len(set(t.key for t in self.targets)) != len(self.targets):
            raise ValueError("duplicate check key")
        return self


class CheckDecision(Model):
    keys: tuple[Id, ...]
    action: Literal["RUN", "COVERED", "REVIEW_SOURCE"]
    reason: Literal[
        "FRESH_REQUIRED",
        "SOURCE_CHANGED",
        "UNKNOWN_INVENTORY",
        "NO_OBSERVATION",
        "INPUTS_CHANGED",
        "INCOMPLETE_OR_FAILED",
        "MATCHED_PRIOR_RUN",
    ]
    origin: Literal["handoff", "session"] | None = None
    evidence_sha256: Digest | None = None


def _decide(
    scope: CheckScope,
    targets: list[CheckTarget],
    observations: tuple[CheckObservation, ...],
    current: str | None,
) -> CheckDecision:
    item = targets[0]
    keys = tuple(t.key for t in targets)
    expected = set(item.expected_cases)
    if current != item.test.content_sha256:
        return CheckDecision(keys=keys, action="REVIEW_SOURCE", reason="SOURCE_CHANGED")
    if any(t.require_fresh for t in targets):
        return CheckDecision(keys=keys, action="RUN", reason="FRESH_REQUIRED")
    if not expected or any(set(t.expected_cases) != expected for t in targets):
        return CheckDecision(keys=keys, action="RUN", reason="UNKNOWN_INVENTORY")
    # A later run of a single parameter may supersede a successful whole
    # test (and vice versa). Never assemble a pass from separate attempts.
    last = next(
        (
            r
            for r in reversed(observations)
            if r.test.runner == item.test.runner
            and r.test.path == item.test.path
            and (
                r.test.symbol == item.test.symbol
                or not r.outcomes
                or any(o.case in expected for o in r.outcomes)
            )
        ),
        None,
    )
    if last is None:
        return CheckDecision(keys=keys, action="RUN", reason="NO_OBSERVATION")
    if last.scope != scope or last.test != item.test:
        return CheckDecision(keys=keys, action="RUN", reason="INPUTS_CHANGED")
    if (
        last.exit_code != 0
        or len(last.outcomes) != len(expected)
        or {r.case for r in last.outcomes if r.status == "passed"} != expected
    ):
        return CheckDecision(keys=keys, action="RUN", reason="INCOMPLETE_OR_FAILED")
    return CheckDecision(
        keys=keys,
        action="COVERED",
        reason="MATCHED_PRIOR_RUN",
        origin=last.origin,
        evidence_sha256=last.evidence_sha256,
    )


def working_digest(file: Path) -> str | None:
    f = safe_path(file)
    return sha(f.read_bytes()) if f.is_file() and f.stat().st_size <= MAX_FILE else None


def _start_plan(
    bound: Binding, request: CheckPlanningRequest, revision: Commit | None = None
) -> tuple[WorkspaceBinding, CodeSnapshot, tuple[CheckDecision, ...]]:
    """Both callers must recheck the snapshot after their last read."""
    scope = request.scope
    require((scope.project_id, scope.workspace_id) == (bound.project_id, bound.workspace_id))
    workspace = bound.workspace(revision)
    code = snapshot(bound.repo)
    require(code.fingerprint == scope.code_fingerprint, "REVISION_CONFLICT")
    grouped: dict[TestLocator, list[CheckTarget]] = {}
    actual: dict[str, str | None] = {}
    for target in request.targets:
        grouped.setdefault(target.test, []).append(target)
        path = target.test.path
        if path not in actual:
            actual[path] = working_digest(bound.repo / path)
    decisions = tuple(
        _decide(scope, targets, request.observations, actual[test.path])
        for test, targets in grouped.items()
    )
    return workspace, code, decisions


def plan_checks(bound: Binding, request: CheckPlanningRequest) -> tuple[CheckDecision, ...]:
    """Group identical selectors. Recheck the workspace even for a prior passing run."""
    _, code, decisions = _start_plan(bound, request)
    require(snapshot(bound.repo).fingerprint == code.fingerprint, "REVISION_CONFLICT")
    return decisions
