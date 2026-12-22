"""Apply proof obligations to current observations and preserve the original handoff advice."""

from .binding import Binding
from .checks import CheckObservation, CheckScope
from .claim_checks import compare_scoped
from .claims import (
    AcceptsFixture,
    Assessment,
    ClaimCheckPlan,
    Conflict,
    Coverage,
    DeliveryReview,
    FixtureBatch,
    Group,
    Inventory,
    MinimumResult,
    PlanInput,
    PlannedClaim,
    PolicyManifest,
    ProbeAttempt,
    SchemaEquals,
    Status,
    Template,
    TestBatch,
    ToolBatch,
)
from .errors import require
from .handoff import HandoffRequest, plan_handoff
from .probes import PROTOCOL


def _finding(
    run: ProbeAttempt,
    status: Status,
    reason: str,
    checked: int,
    expected: int | None,
    complete: bool,
) -> Assessment:
    return Assessment(
        status=status,
        reason=reason,
        freshness="CURRENT",
        coverage=Coverage(checked=checked, expected=expected, complete=complete),
        evidence=(run.artifact,),
    )


def _metadata(spec: Template, group: Group, run: ProbeAttempt) -> Assessment:
    result = run.result
    if isinstance(result, ToolBatch):
        if result.protocol != PROTOCOL:
            return Assessment(reason="UNEXPECTED_PROTOCOL")
        if isinstance(spec, SchemaEquals):
            if spec.subject not in result.tools:
                return Assessment(reason="TOOL_NOT_VISIBLE")
            if result.tools[spec.subject] != spec.expected:
                return _finding(run, "CONTRADICTED", "DIFFERENT_SCHEMA", 1, 1, True)
            return _finding(run, "VERIFIED", "SAME_SCHEMA", 1, 1, True)
        if isinstance(spec, Inventory):
            expected, actual = set(spec.expected), set(result.tools)
            n = len(actual | expected)
            if actual - expected:
                return _finding(
                    run,
                    "CONTRADICTED",
                    "EXTRA_TOOL",
                    n if result.complete else len(actual),
                    n if result.complete else None,
                    result.complete,
                )
            if result.complete:
                if expected - actual:
                    return _finding(run, "CONTRADICTED", "MISSING_TOOL", n, n, True)
                return _finding(run, "VERIFIED", "SAME_INVENTORY", n, n, True)
            if actual:
                return _finding(
                    run, "PARTIALLY_VERIFIED", "PAGINATION_INCOMPLETE", len(actual), None, False
                )
            return Assessment(reason="PAGINATION_INCOMPLETE")
    if isinstance(result, FixtureBatch) and isinstance(spec, AcceptsFixture):
        seen = {case.id for case in result.cases}
        if len(seen) != len(result.cases) or not seen.issubset(group.fixture_ids):
            return Assessment(reason="OBSERVATION_MISMATCH")
        n, total = len(seen), len(group.fixture_ids)
        for case in result.cases:
            if case.accepted != (spec.expected == "accepted"):
                return _finding(
                    run,
                    "CONTRADICTED",
                    "ACCEPTED" if case.accepted else "REJECTED",
                    n,
                    total,
                    n == total,
                )
            if (
                spec.error_type
                and case.error_type != spec.error_type
                or spec.error_location is not None
                and case.error_location != spec.error_location
            ):
                return _finding(
                    run, "CONTRADICTED", "DIFFERENT_REJECTION", n, total, n == total
                )
        if n == total:
            return _finding(run, "VERIFIED", "MATCHING_BEHAVIOR", n, total, True)
        return _finding(run, "PARTIALLY_VERIFIED", "PARTIAL_INPUT_SET", n, total, False)
    return Assessment(reason="OBSERVATION_MISMATCH")


def _tests(
    item: PlannedClaim, group: Group, request: PlanInput, run: ProbeAttempt
) -> Assessment:
    result = run.result
    if not isinstance(result, TestBatch):
        return Assessment(reason="OBSERVATION_MISMATCH")
    targets = {t.key: t for t in request.minimum}
    expected = set(targets[item.minimum_keys[0]].expected_cases)
    if not expected:
        return Assessment(reason="UNKNOWN_INVENTORY")
    universe = {case for k in group.minimum_keys for case in targets[k].expected_cases}
    observed = {o.case: o.status for o in result.outcomes}
    positions = list(dict.fromkeys(targets[k].test for k in group.minimum_keys))
    owner = {
        case: positions.index(targets[k].test)
        for k in group.minimum_keys
        for case in targets[k].expected_cases
    }
    if (
        len(observed) != len(result.outcomes)
        or observed.keys() - universe
        or tuple(owner[o.case] for o in result.outcomes) != result.owners
    ):
        return Assessment(reason="OBSERVATION_MISMATCH")
    statuses = [observed[c] for c in expected if c in observed]
    passed = statuses.count("passed")
    checked, total = passed + statuses.count("failed"), len(expected)
    if "failed" in statuses:
        return _finding(
            run, "CONTRADICTED", "ASSERTION_FAILED", checked, total, checked == total
        )
    if (
        observed.keys() == universe
        and result.collection_ok
        and result.exit_code == 0
        and all(value == "passed" for value in observed.values())
    ):
        return _finding(run, "VERIFIED", "EXACT_CASE_SET", passed, total, True)
    if passed:
        return _finding(run, "PARTIALLY_VERIFIED", "INCOMPLETE_OR_FAILED", passed, total, False)
    return Assessment(reason="INCOMPLETE_OR_FAILED", coverage=Coverage(expected=total))


def assess(
    plan: ClaimCheckPlan,
    policy: PolicyManifest,
    request: PlanInput,
    attempts: tuple[ProbeAttempt, ...],
) -> tuple[dict[str, Assessment], tuple[Conflict, ...]]:
    """Single latest batch wins, including a timeout. No union across attempts."""
    require(
        len(attempts) <= 2
        and [a.ordinal for a in attempts] == sorted({a.ordinal for a in attempts})
        and len({a.attempt_id for a in attempts}) == len(attempts)
        and all(a.group_id in plan.groups for a in attempts),
        "OBSERVATION_MISMATCH",
    )
    latest = {a.group_id: a for a in attempts}
    groups = {g.id: g for g in policy.probe_groups}
    specs = {s.key: s for s in policy.claim_templates}
    results = {}
    for item in plan.claims:
        value = item.assessment
        if item.group and item.group in latest:
            run = latest[item.group]
            group = groups[item.group]
            if (
                run.pin_id != plan.pin.pin_id
                or run.plan_id != plan.plan_id
                or run.runtime_digest != plan.pin.runtime_digest
            ):
                value = Assessment(status="STALE", reason="VIEW_DRIFT", freshness="STALE")
            elif not run.result:
                value = Assessment(reason=run.outcome)
            elif run.result.adapter != group.adapter:
                value = Assessment(reason="OBSERVATION_MISMATCH")
            elif item.minimum_keys:
                value = _tests(item, group, request, run)
            else:
                value = _metadata(specs[item.key], group, run)
        results[item.key] = value
    conflicts = compare_scoped(
        [specs[k] for k in results if k in specs], groups, results, policy.review_owner
    )
    for conflict in conflicts:
        if conflict.kind == "DISPUTED":
            for key in [conflict.left, conflict.right]:
                results[key] = Assessment(reason="DISPUTED", evidence=conflict.witnesses)
    return results, conflicts


def _minimum(
    bound: Binding,
    plan: ClaimCheckPlan,
    policy: PolicyManifest,
    request: PlanInput,
    attempts: tuple[ProbeAttempt, ...],
    results: dict[str, Assessment],
) -> tuple[MinimumResult, ...]:
    if not request.minimum:
        return ()
    pin = plan.pin
    scope = CheckScope(
        project_id=pin.project_id,
        workspace_id=pin.workspace_id,
        code_fingerprint=pin.code_fingerprint,
        runtime_fingerprint=pin.runtime_digest,
    )
    targets = {t.key: t for t in request.minimum}
    by_key = {k: item for item in plan.claims for k in item.minimum_keys}
    observations = []
    latest = {a.group_id: a for a in attempts}
    for item in plan.claims:
        if not (item.minimum_keys and item.group and item.group in latest):
            continue
        run = latest[item.group]
        target = targets[item.minimum_keys[0]]
        batch = run.result
        exact = results[item.key].status == "VERIFIED"
        observations.append(
            CheckObservation(
                scope=scope,
                test=target.test,
                origin="session",
                evidence_sha256=run.artifact,
                exit_code=0
                if exact
                else (batch.exit_code or 1 if isinstance(batch, TestBatch) else 1),
                outcomes=tuple(o for o in batch.outcomes if o.case in target.expected_cases)
                if isinstance(batch, TestBatch)
                else (),
            )
        )
    advice = plan_handoff(
        bound,
        HandoffRequest(
            scope=scope,
            targets=request.minimum,
            observations=tuple(observations),
            task=request.task,
            focus=request.scope,
            roots=policy.roots,
            memory_revision=pin.memory_revision,
            minimum_keys=tuple(targets),
        ),
    )
    output = []
    for row in advice.minimum:
        result = results[by_key[row.key].key]
        qualified = result.status == "VERIFIED" and (
            row.action == "SATISFIED"
            or (row.action == "RUN" and row.reason == "FRESH_REQUIRED")
        )
        output.append(
            MinimumResult(
                key=row.key,
                action=row.action,
                reason=row.reason,
                execution="FULFILLED"
                if qualified
                else "FAILED"
                if result.status == "CONTRADICTED"
                else "PENDING",
            )
        )
    return tuple(output)


def review_delivery(
    bound: Binding,
    plan: ClaimCheckPlan,
    policy: PolicyManifest,
    request: PlanInput,
    attempts: tuple[ProbeAttempt, ...],
) -> DeliveryReview:
    results, conflicts = assess(plan, policy, request, attempts)
    minimum = _minimum(bound, plan, policy, request, attempts, results)
    required = {
        item.key: item.requirement for item in plan.claims if item.requirement != "advisory"
    }
    blocked = any(
        results[k].status == "CONTRADICTED" and req == "must_hold"
        for k, req in required.items()
    ) or any("must_hold" in (required.get(c.left), required.get(c.right)) for c in conflicts)
    incomplete = (
        bool(plan.omissions)
        or any(m.execution != "FULFILLED" for m in minimum)
        or any(results[k].status not in ("VERIFIED", "CONTRADICTED") for k in required)
        or any(c.left in required or c.right in required for c in conflicts)
    )
    return DeliveryReview(
        pin_id=plan.pin.pin_id,
        disposition=(
            "BLOCKED"
            if blocked
            else "INCOMPLETE"
            if incomplete
            else "CHECKED"
            if required
            else "NO_REQUIREMENTS"
        ),
        assessments=results,
        conflicts=conflicts,
        omissions=plan.omissions,
        minimum=minimum,
    )
