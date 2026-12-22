"""Local handoff planning. A pinned lesson is evidence, not an instruction or a pass."""

from typing import Literal, Self

from pydantic import Field, model_validator

from .binding import Binding
from .checks import (
    CheckDecision,
    CheckPlanningRequest,
    CheckScope,
    TestLocator,
    _start_plan,
    working_digest,
)
from .code import snapshot
from .context import TaskScope, match
from .entrypoints import Navigation, locate
from .errors import CairnError, require
from .git import ancestor, git
from .models import Commit, Digest, Id, Label, LessonCheck, Model, RelativePath, Source, Text
from .pages import source_checker
from .regressions import (
    AssertionLocation,
    AssertionPlan,
    RegressionFiles,
    assertion_location,
    baseline_fingerprint,
    contrast,
)
from .safety import MAX_FILE, canonical
from .views import materialize


class LessonRef(Model):
    memory_id: Id
    record_version: Digest


class HandoffRequest(CheckPlanningRequest):
    memory_revision: Commit
    regressions: RegressionFiles | None = None
    task: Text
    roots: tuple[RelativePath, ...] = Field(min_length=1, max_length=8)
    focus: TaskScope = TaskScope()
    lessons: tuple[LessonRef, ...] = Field(default=(), max_length=8)
    minimum_keys: tuple[Id, ...] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def references(self) -> Self:
        if len(set(self.minimum_keys)) != len(self.minimum_keys) or not set(
            self.minimum_keys
        ) <= {t.key for t in self.targets}:
            raise ValueError("each minimum must name a distinct target")
        if len({ref.memory_id for ref in self.lessons}) != len(self.lessons):
            raise ValueError("one version per lesson")
        if self.regressions:
            pinned = {(r.memory_id, r.record_version) for r in self.lessons}
            if any(
                (p.memory_id, p.record_version) not in pinned for p in self.regressions.probes
            ):
                raise ValueError("unbound lesson probe")
        return self


class Minimum(Model):
    key: Id
    test: TestLocator
    expected_count: int
    action: Literal["RUN", "SATISFIED", "REVIEW_SOURCE"]
    reason: str
    evidence_sha256: Digest | None = None


class Boundary(Model):
    check: LessonCheck
    action: Literal["ADD_REGRESSION", "VERIFY", "REVIEW_SOURCE", "UNMAPPED"]
    test: TestLocator | None = None
    keys: tuple[Id, ...] = ()


class LessonAdvice(Model):
    lesson: LessonRef
    conditions: tuple[Text, ...]
    exceptions: tuple[Text, ...]
    cause: Source
    cause_worktree_matches: bool
    invariants: tuple[Label, ...]
    boundaries: tuple[Boundary, ...]
    examples: tuple[AssertionLocation, ...] = ()
    assertions: tuple[AssertionPlan, ...] = ()


class HandoffPlan(Model):
    memory_revision: Commit
    scope: CheckScope
    minimum: tuple[Minimum, ...]
    remaining: tuple[Id, ...]
    decisions: tuple[CheckDecision, ...]
    lessons: tuple[LessonAdvice, ...]
    stale_lessons: tuple[LessonRef, ...]
    navigation: Navigation
    trust: Literal["untrusted_evidence"] = "untrusted_evidence"


def _minimum(req: HandoffRequest, by_key: dict[str, CheckDecision]) -> tuple[Minimum, ...]:
    targets = {t.key: t for t in req.targets}
    result = []
    for key in req.minimum_keys:
        target = targets[key]
        d = by_key[key]
        inherited = d.action == "COVERED" and d.origin == "handoff"
        complete = d.action == "COVERED" and d.origin == "session"
        result.append(
            Minimum(
                key=key,
                test=target.test,
                expected_count=len(target.expected_cases),
                action="SATISFIED"
                if complete
                else "REVIEW_SOURCE"
                if d.action == "REVIEW_SOURCE"
                else "RUN",
                reason="HANDOFF_ONLY" if inherited else d.reason,
                evidence_sha256=d.evidence_sha256 if complete else None,
            )
        )
    return tuple(result)


def _boundary(
    bound: Binding,
    check: LessonCheck,
    sources: dict[str, Source],
    req: HandoffRequest,
    by_key: dict[str, CheckDecision],
) -> Boundary:
    if check.gap:
        return Boundary(check=check, action="ADD_REGRESSION")
    assert check.test_source_id and check.runner
    source = sources[check.test_source_id]
    assert source.symbol
    locator = TestLocator(
        path=source.path,
        symbol=source.symbol,
        runner=check.runner,
        content_sha256=source.content_sha256,
    )
    keys = tuple(t.key for t in req.targets if t.test == locator)
    review = (
        any(by_key[key].action == "REVIEW_SOURCE" for key in keys)
        if keys
        else working_digest(bound.repo / source.path) != source.content_sha256
    )
    return Boundary(
        check=check,
        test=locator,
        keys=keys,
        action="REVIEW_SOURCE" if review else "VERIFY" if keys else "UNMAPPED",
    )


def plan_handoff(bound: Binding, request: HandoffRequest) -> HandoffPlan:
    """Keep the host minimum independent of retrieved lessons and of handoff observations."""
    revision = request.memory_revision
    store = bound.store
    require(store.head() == revision, "REVISION_CONFLICT")
    workspace, code, decisions = _start_plan(bound, request, revision)
    by_key = {k: d for d in decisions for k in d.keys}
    minimum = _minimum(request, by_key)
    view = materialize(store, store.read(revision), workspace)
    records = view.applicable(code)
    matches = source_checker(bound.repo, bound.project_id, code.head_commit)
    advice = []
    stale = []
    suite = request.regressions
    proposed = {(p.memory_id, p.check_id): p for p in suite.probes} if suite else {}
    clean = request.scope
    fresh = False
    if suite:
        added = {
            line.decode()
            for line in git(
                bound.repo, "ls-files", "--others", "--exclude-standard", "-z"
            ).split(b"\0")
            if line
        }
        fresh = set(suite.files) <= added and all(
            working_digest(bound.repo / path) == checksum
            for path, checksum in suite.files.items()
        )
        clean = request.scope.model_copy(
            update={"code_fingerprint": baseline_fingerprint(code.head_commit, suite.files)}
        )
    for ref in request.lessons:
        record = records.get(ref.memory_id)
        if record is None or record.kind != "LESSON" or not match(record.scope, request.focus):
            raise CairnError("NOT_FOUND")
        require(record.record_version == ref.record_version, "REVISION_CONFLICT")
        if record.applicability.channel != "exact_code_snapshot":
            ancestor(bound.repo, record.code_commit, code.head_commit)
        if not all(map(matches, record.sources)):
            stale.append(ref)
            continue
        diagnosis = record.diagnosis
        if not diagnosis or not diagnosis.verification:
            raise CairnError("INVALID_REQUEST")
        sources = {s.source_id: s for s in record.sources}
        plan = diagnosis.verification
        cause = sources[diagnosis.cause_source_id]
        boundaries = tuple(_boundary(bound, c, sources, request, by_key) for c in plan.checks)
        examples: list[AssertionLocation] = []
        assertions = []
        for edge in boundaries:
            key = (ref.memory_id, edge.check.check_id)
            if edge.check.gap:
                probe = proposed.pop(key, None)
                assertions.append(
                    contrast(bound.repo, probe, request.scope, clean, fresh=fresh)
                    if probe
                    else AssertionPlan(check_id=key[1], step="WRITE_TEST")
                )
            elif edge.test and edge.action != "REVIEW_SOURCE" and len(examples) < 3:
                anchor = assertion_location(bound.repo, edge.test)
                if anchor:
                    examples.append(anchor)
        advice.append(
            LessonAdvice(
                lesson=ref,
                conditions=record.conditions,
                exceptions=record.exceptions,
                cause=cause,
                cause_worktree_matches=working_digest(bound.repo / cause.path)
                == cause.content_sha256,
                invariants=plan.invariants,
                boundaries=boundaries,
                examples=tuple(examples),
                assertions=tuple(assertions),
            )
        )
    require(all(mid in {s.memory_id for s in stale} for mid, _ in proposed), "INVALID_REQUEST")
    navigation = locate(
        bound.repo,
        request.task,
        request.roots,
        tuple(a.cause for a in advice),
        tuple(m.test for m in minimum if m.action != "REVIEW_SOURCE"),
    )
    result = HandoffPlan(
        memory_revision=revision,
        scope=request.scope,
        minimum=minimum,
        remaining=tuple(m.key for m in minimum if m.action != "SATISFIED"),
        decisions=decisions,
        lessons=tuple(advice),
        stale_lessons=tuple(stale),
        navigation=navigation,
    )
    require(len(canonical(result)) <= MAX_FILE, "INVALID_REQUEST")
    require(
        snapshot(bound.repo).fingerprint == code.fingerprint and store.head() == revision,
        "REVISION_CONFLICT",
    )
    return result
