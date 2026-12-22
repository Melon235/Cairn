"""Per-turn verification types. Never part of the published memory or MCP schema."""

from pathlib import PurePosixPath
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .checks import CaseOutcome, CheckTarget
from .claim_fixtures import dimensions
from .context import TaskScope
from .models import Commit, Digest, Id, Label, RelativePath, Text
from .safety import digest

EXTRACTOR = "cairn.claims.python.v1"
MAX_IPC = 128 * 1024
MAX_CLAIMS = 8
MAX_BATCHES = 2
Symbol = Annotated[str, Field(pattern=r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$", max_length=96)]
Predicate = Literal[
    "defines_symbol", "tool_set_equals", "schema_equals", "accepts_fixture", "test_cases_pass"
]
Status = Literal["VERIFIED", "CONTRADICTED", "PARTIALLY_VERIFIED", "UNKNOWN", "STALE"]
Requirement = Literal["answer", "must_hold", "advisory"]


class Private(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, validate_default=True)


class Match(Private):
    all_terms: tuple[Label, ...] = Field(default=(), max_length=8)
    # Optional additional constraint. An empty term list means always in this policy.
    scope: TaskScope = TaskScope()


class ClaimSpec(Private):
    key: Id
    subject: Symbol
    match: Match = Match()
    requirement: Requirement = "answer"
    modality: Literal["IS", "SHOULD", "PLANNED"] = "IS"
    conditions: dict[Id, Label] = Field(default_factory=dict, max_length=8)
    exceptions: tuple[Label, ...] = Field(default=(), max_length=8)
    source_refs: tuple[RelativePath, ...] = Field(default=(), max_length=4)
    valid_from: Commit | None = None
    valid_until: Commit | None = None

    @property
    def version(self) -> str:
        return digest(["claim-v1", self.model_dump(mode="json")])


class Definition(ClaimSpec):
    predicate: Literal["defines_symbol"]
    path: RelativePath
    kind: Literal["function", "async_function", "class"] = "function"
    quantifier: Literal["EXISTS"] = "EXISTS"
    expected: bool = True


class RuntimeClaim(ClaimSpec):
    probe_group: Id
    quantifier: Literal["ALL"] = "ALL"


class Inventory(RuntimeClaim):
    predicate: Literal["tool_set_equals"]
    expected: tuple[Id, ...] = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if len(set(self.expected)) != len(self.expected):
            raise ValueError("duplicate tool")
        return self


class SchemaEquals(RuntimeClaim):
    predicate: Literal["schema_equals"]
    expected: Digest


class AcceptsFixture(RuntimeClaim):
    predicate: Literal["accepts_fixture"]
    expected: Literal["accepted", "rejected"]
    error_type: Id | None = None
    error_location: tuple[str | int, ...] | None = Field(default=None, max_length=16)


Template = Annotated[
    Definition | Inventory | SchemaEquals | AcceptsFixture, Field(discriminator="predicate")
]


class Group(Private):
    id: Id
    adapter: Literal["mcp_inventory", "request_fixture", "pytest_minimum"]
    endpoint_id: Literal["cairn_change_request_v1", "cairn_mcp_v1", "pytest_v1"]
    fixture_ids: tuple[Id, ...] = Field(default=(), max_length=32)
    minimum_keys: tuple[Id, ...] = Field(default=(), max_length=8)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        endpoints = {
            "request_fixture": "cairn_change_request_v1",
            "mcp_inventory": "cairn_mcp_v1",
            "pytest_minimum": "pytest_v1",
        }
        if endpoints[self.adapter] != self.endpoint_id:
            raise ValueError("unsupported endpoint")
        for name in self.fixture_ids:
            dimensions(name)
        for keys, kind in [
            (self.fixture_ids, "request_fixture"),
            (self.minimum_keys, "pytest_minimum"),
        ]:
            if len(set(keys)) != len(keys) or bool(keys) != (self.adapter == kind):
                raise ValueError("wrong inputs for adapter")
        return self


class FinalAnswer(Private):
    """Operator-selected delivery format. Never infer these controls from model text."""

    entry_key: Id
    scope: Literal["definition", "checks", "repair"]
    citation: Literal["required", "empty"]
    # Leave room for the entry and a minimum check in the eight-claim plan.
    read_keys: tuple[Id, ...] = Field(default=(), max_length=MAX_CLAIMS - 2)


class PolicyManifest(Private):
    schema_version: Literal[1] = Field(alias="schema")
    policy_id: Id
    review_owner: Id | None = None
    project_id: Id
    workspace_id: Id
    roots: tuple[RelativePath, ...] = Field(min_length=1, max_length=8)
    test_roots: tuple[RelativePath, ...] = Field(default=(), max_length=8)
    execution_mode: Literal["static", "isolated"] = "static"
    claim_templates: tuple[Template, ...] = Field(default=(), max_length=64)
    probe_groups: tuple[Group, ...] = Field(default=(), max_length=16)
    final_answer: FinalAnswer | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        groups = {g.id: g for g in self.probe_groups}
        tests = [key for g in self.probe_groups for key in g.minimum_keys]
        if len(groups) != len(self.probe_groups) or len(set(tests)) != len(tests):
            raise ValueError("duplicate check group or minimum")
        templates = {c.key: c for c in self.claim_templates}
        if len(templates) != len(self.claim_templates):
            raise ValueError("duplicate claim")
        answer = self.final_answer
        if answer is not None:
            paths: set[str] = set()
            for key in (answer.entry_key, *answer.read_keys):
                source = templates.get(key)
                if (
                    not isinstance(source, Definition)
                    or source.modality != "IS"
                    or not source.expected
                    or source.exceptions
                    or source.conditions
                    or source.requirement == "advisory"
                    or len(source.path.encode()) > 220
                    or source.path in paths
                ):
                    raise ValueError("answer requires distinct affirmative source definitions")
                paths.add(source.path)
            if answer.scope == "definition":
                if tests or templates[answer.entry_key].requirement != "answer":
                    raise ValueError(
                        "definition question requires an answer, not a precondition"
                    )
            elif self.execution_mode != "isolated" or len(tests) != 1:
                raise ValueError("one isolated test target is required for a single citation")
        for c in self.claim_templates:
            if c.key.startswith("minimum_"):
                raise ValueError("reserved key")
            if isinstance(c, Definition):
                if not c.path.endswith(".py") or not inside(c.path, self.roots):
                    raise ValueError("outside approved source roots")
                continue
            adapter = "request_fixture" if isinstance(c, AcceptsFixture) else "mcp_inventory"
            if c.probe_group not in groups or groups[c.probe_group].adapter != adapter:
                raise ValueError("unbound group")
            if isinstance(c, (Inventory, SchemaEquals)) and c.conditions:
                raise ValueError("the approved inventory uses a fixed protocol and visibility")
            if isinstance(c, AcceptsFixture):
                if c.subject != "ChangeRequest.model_validate":
                    raise ValueError("unknown fixture target")
                if c.expected == "accepted" and (c.error_type or c.error_location is not None):
                    raise ValueError("unexpected rejection constraint")
                dim = c.conditions.get("dimension")
                if (
                    set(c.conditions) - {"operation", "dimension"}
                    or c.conditions.get("operation", "create") != "create"
                    or dim
                    and any(
                        set(dimensions(key)) != {dim}
                        for key in groups[c.probe_group].fixture_ids
                    )
                ):
                    raise ValueError("fixture does not meet conditions")
        return self


def inside(path: str, roots: tuple[str, ...]) -> bool:
    return any(PurePosixPath(path).is_relative_to(root) for root in roots)


class PlanInput(Private):
    task: Text
    scope: TaskScope = TaskScope()
    head: Commit
    snapshot: Digest
    revision: Commit
    minimum: tuple[CheckTarget, ...] = Field(default=(), max_length=8)


class ViewPin(Private):
    project_id: Id
    workspace_id: Id
    repo_id: Digest
    head: Commit
    code_fingerprint: Digest
    memory_revision: Commit
    scope_digest: Digest
    rules_digest: Digest
    runtime_digest: Digest
    policy_digest: Digest
    minimum_digest: Digest
    extractor_version: str = EXTRACTOR

    @property
    def pin_id(self) -> str:
        return digest(self)


class EvidenceAnchor(Private):
    path: RelativePath
    file_sha256: Digest
    start: int = Field(ge=1)
    end: int = Field(ge=1)
    span_sha256: Digest


class DependencyFacet(Private):
    input_id: RelativePath
    facet: Literal["definition", "registration", "fields", "implementation", "test"]
    digest: Digest
    resolved: bool
    anchors: tuple[EvidenceAnchor, ...] = ()
    omissions: tuple[str, ...] = ()


class Coverage(Private):
    checked: int = Field(default=0, ge=0, le=512)
    expected: int | None = Field(default=None, ge=0, le=512)
    complete: bool = False

    @model_validator(mode="after")
    def closed(self) -> Self:
        if self.complete and (not self.checked or self.checked != self.expected):
            raise ValueError("incomplete set")
        return self


class Assessment(Private):
    status: Status = "UNKNOWN"
    reason: Id = "NO_OBSERVATION"
    freshness: Literal["CURRENT", "STALE", "UNDETERMINED"] = "UNDETERMINED"
    coverage: Coverage = Coverage()
    evidence: tuple[Digest, ...] = Field(default=(), max_length=8)

    @model_validator(mode="after")
    def supported(self) -> Self:
        if (self.status == "STALE") != (self.freshness == "STALE"):
            raise ValueError("inconsistent freshness")
        if self.status not in {"STALE", "UNKNOWN"}:
            if self.freshness != "CURRENT" or not self.evidence or not self.coverage.checked:
                raise ValueError("missing current evidence")
            if self.status == "VERIFIED" and not self.coverage.complete:
                raise ValueError("incomplete verification")
            if self.status == "PARTIALLY_VERIFIED" and self.coverage.complete:
                raise ValueError("inconsistent coverage")
        return self


class PlannedClaim(Private):
    key: Id
    version: Digest
    predicate: Predicate
    subject: Label
    requirement: Requirement
    group: Id | None = None
    minimum_keys: tuple[Id, ...] = ()
    dependency: DependencyFacet | None = None
    assessment: Assessment = Assessment()


class Conflict(Private):
    left: Id
    right: Id
    left_version: Digest
    right_version: Digest
    comparable_scope: Digest
    kind: Literal["DISPUTED", "DEVIATION", "INCOMPATIBLE_REQUIREMENTS"]
    witnesses: tuple[Digest, ...]
    state: Literal["OPEN"] = "OPEN"
    owner: Id | None = None
    reopen_if: Literal["SOURCE_SCOPE_OR_POLICY_CHANGED"] = "SOURCE_SCOPE_OR_POLICY_CHANGED"


class ClaimCheckPlan(Private):
    pin: ViewPin
    claims: tuple[PlannedClaim, ...] = Field(max_length=MAX_CLAIMS)
    groups: tuple[Id, ...] = Field(max_length=MAX_BATCHES)
    omissions: tuple[Id, ...] = ()
    conflicts: tuple[Conflict, ...] = ()

    @property
    def plan_id(self) -> str:
        return digest(self)


class TestBatch(Private):
    adapter: Literal["pytest_minimum"]
    exit_code: int
    collection_ok: bool
    outcomes: tuple[CaseOutcome, ...] = Field(max_length=512)
    owners: tuple[int, ...] = Field(max_length=512)


class FixtureResult(Private):
    id: Id
    accepted: bool
    error_type: Id | None = None
    error_location: tuple[str | int, ...] | None = Field(default=None, max_length=16)

    @model_validator(mode="after")
    def checked(self) -> Self:
        if (self.error_type is None) != self.accepted or (
            self.error_location is None
        ) != self.accepted:
            raise ValueError("inconsistent fixture result")
        return self


class FixtureBatch(Private):
    adapter: Literal["request_fixture"]
    cases: tuple[FixtureResult, ...] = Field(min_length=1, max_length=32)


class ToolBatch(Private):
    adapter: Literal["mcp_inventory"]
    tools: dict[Id, Digest] = Field(max_length=128)
    protocol: Label
    complete: bool


Batch = Annotated[TestBatch | FixtureBatch | ToolBatch, Field(discriminator="adapter")]


class ProbeAttempt(Private):
    plan_id: Digest
    pin_id: Digest
    group_id: Id
    attempt_id: Id
    ordinal: int = Field(ge=1, le=MAX_BATCHES)
    outcome: Literal["OBSERVED", "CANCELLED", "TIMEOUT", "INCOMPLETE"]
    runtime_digest: Digest
    input_digest: Digest
    elapsed_ms: int = Field(ge=0)
    result: Batch | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (self.outcome == "OBSERVED") != (self.result is not None):
            raise ValueError("missing result")
        return self

    @property
    def artifact(self) -> str:
        return digest(self)


class SignedAttempt(Private):
    attempt: ProbeAttempt
    proof: Digest


class MinimumResult(Private):
    key: Id
    action: Literal["RUN", "REVIEW_SOURCE", "SATISFIED"]
    reason: Id
    execution: Literal["FULFILLED", "PENDING", "FAILED"]


class DeliveryReview(Private):
    pin_id: Digest
    disposition: Literal["CHECKED", "BLOCKED", "INCOMPLETE", "NO_REQUIREMENTS", "UNCONFIRMED"]
    assessments: dict[Id, Assessment]
    conflicts: tuple[Conflict, ...]
    omissions: tuple[Id, ...]
    minimum: tuple[MinimumResult, ...]
