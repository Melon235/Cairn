"""Deterministic planning over a pinned view. No subprocess is started for a probe here."""

import re
import sys
from itertools import combinations
from pathlib import Path
from typing import Literal

from .checks import CheckTarget, TestLocator, working_digest
from .claim_dependencies import Sources, Unresolved, read_source
from .claims import (
    MAX_BATCHES,
    MAX_CLAIMS,
    AcceptsFixture,
    Assessment,
    ClaimCheckPlan,
    ClaimSpec,
    Conflict,
    Definition,
    Group,
    PlanInput,
    PlannedClaim,
    PolicyManifest,
    SchemaEquals,
    Template,
    ViewPin,
    inside,
)
from .code import snapshot
from .context import matches_record
from .errors import CairnError, require
from .git import git
from .models import MANDATORY, Id
from .safety import digest, sha
from .service import MemoryService


def _term(task: str, term: str) -> bool:
    if not term.isascii():
        return term.casefold() in task.casefold()
    return bool(
        re.search(r"(?<![a-zA-Z0-9_])" + re.escape(term) + r"(?![a-zA-Z0-9_])", task, re.I)
    )


def in_version(repo: Path, head: str, spec: ClaimSpec) -> bool:
    """Half-open ancestry range. Fail rather than guess the order of divergent histories."""

    def reached(mark: str) -> bool:
        base = git(repo, "merge-base", head, mark).decode().strip()
        require(base in {mark, head}, "REVISION_CONFLICT")
        return base == mark

    if spec.valid_from and spec.valid_until:
        require(
            git(repo, "merge-base", spec.valid_from, spec.valid_until).decode().strip()
            == spec.valid_from
            and spec.valid_until != spec.valid_from,
            "INVALID_REQUEST",
        )
    return (not spec.valid_from or reached(spec.valid_from)) and (
        not spec.valid_until or not reached(spec.valid_until)
    )


def activated(spec: ClaimSpec, request: PlanInput) -> bool:
    if not all(_term(request.task, term) for term in spec.match.all_terms):
        return False
    wanted = spec.match.scope
    # Approval uses an exact, conjunctive subset, not the OR matching used for retrieval.
    return (
        set(wanted.paths) <= set(request.scope.paths)
        and set(wanted.modules) <= set(request.scope.modules)
        and set(wanted.concepts) <= set(request.scope.concepts)
    )


def _comparable(spec: Template, groups: dict[str, Group]) -> str:
    inputs: object = (
        (spec.path, spec.kind)
        if isinstance(spec, Definition)
        else (
            groups[spec.probe_group].endpoint_id,
            sorted(groups[spec.probe_group].fixture_ids),
        )
    )
    return digest(
        [
            spec.predicate,
            spec.subject,
            inputs,
            spec.match.scope.model_dump(mode="json"),
            spec.conditions,
            spec.exceptions,
            spec.quantifier,
        ]
    )


def compare_scoped(
    specs: list[Template],
    groups: dict[str, Group],
    results: dict[str, Assessment],
    owner: Id | None = None,
) -> tuple[Conflict, ...]:
    """Call after effective-version and scope filtering, with observations from one pin."""
    conflicts = []
    for a, b in combinations(specs, 2):
        scope = _comparable(a, groups)
        if (
            a.exceptions
            or b.exceptions
            or "PLANNED" in {a.modality, b.modality}
            or scope != _comparable(b, groups)
        ):
            continue
        left, right = results[a.key], results[b.key]
        if {left.reason, right.reason} & {"SOURCE_CHANGED", "EXCEPTION_REVIEW"}:
            continue
        if isinstance(a, AcceptsFixture) and isinstance(b, AcceptsFixture):
            # Differences in the required diagnostic alone do not prove opposite outcomes.
            if a.expected == b.expected and (a.error_type, a.error_location) != (
                b.error_type,
                b.error_location,
            ):
                continue
        same = a.expected == b.expected
        if isinstance(a.expected, tuple) and isinstance(b.expected, tuple):
            same = set(a.expected) == set(b.expected)
        witnesses = (*left.evidence, *right.evidence)
        kind: Literal["DISPUTED", "DEVIATION", "INCOMPATIBLE_REQUIREMENTS"]
        if a.modality == b.modality == "SHOULD" and not same:
            kind = "INCOMPATIBLE_REQUIREMENTS"
        elif a.modality == b.modality == "IS" and (
            (not same and left.status == right.status == "VERIFIED")
            or (same and {left.status, right.status} == {"VERIFIED", "CONTRADICTED"})
        ):
            kind = "DISPUTED"
        elif (
            {a.modality, b.modality} == {"IS", "SHOULD"}
            and ((left if a.modality == "SHOULD" else right).status == "CONTRADICTED")
            and (left if a.modality == "IS" else right).status in {"VERIFIED", "CONTRADICTED"}
        ):
            kind = "DEVIATION"
        else:
            continue
        conflicts.append(
            Conflict(
                left=a.key,
                right=b.key,
                kind=kind,
                witnesses=tuple(dict.fromkeys(witnesses)),
                left_version=a.version,
                right_version=b.version,
                comparable_scope=scope,
                owner=owner,
            )
        )
    return tuple(conflicts)


def _minimum(request: PlanInput, policy: PolicyManifest) -> list[PlannedClaim]:
    approved = {key: g.id for g in policy.probe_groups for key in g.minimum_keys}
    targets = {t.key: t for t in request.minimum}
    require(
        len(targets) == len(request.minimum) and set(approved) <= targets.keys(),
        "INVALID_REQUEST",
    )
    by_test: dict[TestLocator, list[CheckTarget]] = {}
    for target in request.minimum:
        if target.key in approved:
            require(
                inside(target.test.path, policy.test_roots) and target.test.runner == "pytest"
            )
        by_test.setdefault(target.test, []).append(target)
    out = []
    for items in by_test.values():
        keys = tuple(t.key for t in items)
        groups = {approved.get(k) for k in keys}
        require(
            len(groups) == 1 and len({frozenset(t.expected_cases) for t in items}) == 1,
            "INVALID_REQUEST",
        )
        group = next(iter(groups))
        out.append(
            PlannedClaim(
                key="minimum_" + digest(keys)[:24],
                version=digest([t.model_dump(mode="json") for t in items]),
                predicate="test_cases_pass",
                subject=keys[0],
                requirement="must_hold",
                group=group,
                minimum_keys=keys,
                assessment=Assessment(
                    reason="NOT_RUN" if items[0].expected_cases else "UNKNOWN_INVENTORY"
                ),
            )
        )
    return out


def plan_for_view(
    repo: Path, policy: PolicyManifest, request: PlanInput, pin: ViewPin
) -> ClaimCheckPlan:
    sources = Sources(lambda path: read_source(repo, path), policy.roots)
    groups = {g.id: g for g in policy.probe_groups}
    items = _minimum(request, policy)
    specs = []
    omissions = []
    for spec in sorted(
        policy.claim_templates,
        key=lambda s: ("must_hold", "answer", "advisory").index(s.requirement),
    ):
        if not activated(spec, request) or not in_version(repo, pin.head, spec):
            continue
        if spec.modality == "PLANNED":
            continue
        if len(items) >= MAX_CLAIMS:
            if spec.requirement != "advisory":
                omissions.append(spec.key)
            continue
        specs.append(spec)
        group = None
        if isinstance(spec, Definition):
            facet, assessment = sources.definition(spec)
        else:
            group = spec.probe_group
            tool = None
            if isinstance(spec, SchemaEquals):
                tool = spec.subject
            elif isinstance(spec, AcceptsFixture):
                tool = "change_capture"
            facet = sources.projection(
                "src/cairn/server.py", tool, behavior=isinstance(spec, AcceptsFixture)
            )
            assessment = Assessment(reason="RUNTIME_REQUIRED")
        try:
            sources_valid = all(
                inside(ref, policy.roots)
                and sha(read_source(repo, ref)) == sha(git(repo, "show", pin.head + ":" + ref))
                for ref in spec.source_refs
            )
        except (OSError, ValueError, CairnError, Unresolved):
            sources_valid = False
        if spec.exceptions or not sources_valid:
            # The policy language deliberately cannot evaluate arbitrary natural-language exceptions.
            group = None
            assessment = Assessment(
                reason="EXCEPTION_REVIEW" if sources_valid else "SOURCE_CHANGED"
            )
        items.append(
            PlannedClaim(
                key=spec.key,
                version=spec.version,
                predicate=spec.predicate,
                subject=spec.subject,
                requirement=spec.requirement,
                group=group,
                dependency=facet,
                assessment=assessment,
            )
        )
    eligible = list(dict.fromkeys(item.group for item in items if item.group))
    if policy.execution_mode == "static":
        eligible = []
    permitted = tuple(eligible[:MAX_BATCHES])
    conflicts = compare_scoped(
        specs, groups, {c.key: c.assessment for c in items}, policy.review_owner
    )
    return ClaimCheckPlan(
        pin=pin,
        claims=tuple(items),
        groups=permitted,
        omissions=tuple(omissions),
        conflicts=conflicts,
    )


def build_plan(
    service: MemoryService,
    policy: PolicyManifest,
    request: PlanInput,
    policy_digest: str,
    runtime_digest: str | None = None,
) -> ClaimCheckPlan:
    bound = service.bound
    require((bound.project_id, bound.workspace_id) == (policy.project_id, policy.workspace_id))
    state = service.read()
    require(
        state.revision == request.revision
        and state.code.fingerprint == request.snapshot
        and state.code.head_commit == request.head,
        "REVISION_CONFLICT",
    )
    rules = sorted(
        (r.memory_id, r.record_version, matches_record(r, request.scope))
        for r in state.view.applicable(state.code).values()
        if r.kind in MANDATORY
    )
    pin = ViewPin(
        project_id=bound.project_id,
        workspace_id=bound.workspace_id,
        repo_id=digest(bound.repo_root),
        head=request.head,
        code_fingerprint=request.snapshot,
        memory_revision=request.revision,
        scope_digest=digest([request.task, request.scope.model_dump(mode="json")]),
        rules_digest=digest(rules),
        policy_digest=policy_digest,
        runtime_digest=runtime_digest or digest([sys.executable, sys.version]),
        minimum_digest=digest(
            [
                (t.model_dump(mode="json"), working_digest(bound.repo / t.test.path))
                for t in request.minimum
            ]
        ),
    )
    plan = plan_for_view(bound.repo, policy, request, pin)
    require(
        snapshot(bound.repo).fingerprint == request.snapshot
        and service.store.head() == state.revision,
        "REVISION_CONFLICT",
    )
    return plan
