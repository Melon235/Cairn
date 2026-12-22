"""Wire and storage contracts. Client input has no authority fields."""

from datetime import UTC, datetime
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from .safety import (
    COMMIT_PATTERN,
    DIGEST_PATTERN,
    ID_PATTERN,
    canonical,
    digest,
    normalized,
    relative,
)

Id = Annotated[str, Field(pattern=ID_PATTERN)]
Commit = Annotated[str, Field(pattern=COMMIT_PATTERN)]
Digest = Annotated[str, Field(pattern=DIGEST_PATTERN)]
RelativePath = Annotated[str, AfterValidator(relative)]
Pattern = Annotated[str, AfterValidator(lambda s: relative(s, glob=True))]
Kind = Literal[
    "BUSINESS_RULE",
    "ENGINEERING_CONVENTION",
    "ARCHITECTURE_DECISION",
    "IMPLEMENTATION_FACT",
    "LESSON",
    "DOMAIN_CONCEPT",
]
Lifecycle = Literal["proposed", "accepted", "superseded", "deprecated", "rejected"]
Validation = Literal[
    "source_checked", "client_reported", "trusted_run_verified", "needs_review"
]
Channel = Literal["workspace", "main", "exact_code_snapshot"]
Edge = Literal["applies_to", "justified_by", "implemented_by", "verified_by", "supersedes"]
MANDATORY = frozenset({"BUSINESS_RULE", "ENGINEERING_CONVENTION"})


def now() -> str:
    return datetime.now(UTC).isoformat()


def nonblank(text: str) -> str:
    if not text.strip() or "\x00" in text:
        raise ValueError("expected non-blank text")
    return normalized(text)


Text = Annotated[str, AfterValidator(nonblank), Field(max_length=32768)]
Label = Annotated[str, AfterValidator(nonblank), Field(max_length=256)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True)


class ProjectBinding(Model):
    project_id: Id
    policy_version: Literal[1] = 1
    workspace_id: Id
    repo_root: str
    home: str
    actor: Id


class WorkspaceBinding(Model):
    workspace_id: Id
    base_code_commit: Commit
    base_memory_revision: Commit
    root_digest: Digest
    state: Literal["active", "blocked"] = "active"


class CodeSnapshot(Model):
    head_commit: Commit
    dirty_patch_sha256: Digest | None
    untracked_manifest_sha256: Digest | None
    captured_at: str
    validation_state: Literal["source_checked", "client_reported"]

    @property
    def fingerprint(self) -> str:
        return digest(self.model_dump(exclude={"captured_at", "validation_state"}))

    @property
    def dirty(self) -> bool:
        return self.dirty_patch_sha256 is not None or self.untracked_manifest_sha256 is not None


class Scope(Model):
    concepts: tuple[Label, ...] = ()
    modules: tuple[Label, ...] = ()
    paths: tuple[Pattern, ...] = ()


class CodeReference(Model):
    repo: Id
    code_commit: Commit
    path: RelativePath
    symbol: Label | None = None
    content_sha256: Digest


class Source(CodeReference):
    source_id: Id
    kind: Literal["design_document", "code", "test", "decision", "requirement"]


class Relation(Model):
    type: Edge
    target_id: Id
    source_ids: tuple[Id, ...] = Field(min_length=1, max_length=32)


class LessonCheck(Model):
    """One observable failure and how to distinguish it, never a shell command."""

    check_id: Id
    failure_mode: Label
    exercise: Label
    expected: Label
    test_source_id: Id | None = Field(default=None, exclude_if=lambda v: v is None)
    runner: Literal["pytest", "node_test", "unittest"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    gap: Label | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def check_locator(self) -> Self:
        if bool(self.runner) != bool(self.test_source_id) or bool(self.runner) == bool(
            self.gap
        ):
            raise ValueError(
                "supply either a test source and runner, or a missing evidence note"
            )
        return self


class VerificationPlan(Model):
    """Conditional advice for a human or host to review in the current checkout."""

    invariants: tuple[Label, ...] = Field(min_length=1, max_length=6)
    checks: tuple[LessonCheck, ...] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def distinct_checks(self) -> Self:
        if len({check.check_id for check in self.checks}) != len(self.checks):
            raise ValueError("check IDs must be unique within a plan")
        return self


class Diagnosis(Model):
    """A sourced explanation, never an assertion that a test has passed."""

    symptom: Text
    cause: Text
    regression: Text
    cause_source_id: Id
    test_source_id: Id
    verification: VerificationPlan | None = Field(default=None, exclude_if=lambda v: v is None)


class Draft(Model):
    kind: Kind
    title: Label
    body: Text
    conditions: tuple[Text, ...] = ()
    exceptions: tuple[Text, ...] = ()
    scope: Scope = Scope()
    sources: tuple[Source, ...] = Field(min_length=1, max_length=32)
    relations: tuple[Relation, ...] = Field(default=(), max_length=64)
    diagnosis: Diagnosis | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def check_sources(self) -> Self:
        ids = {s.source_id for s in self.sources}
        if len(ids) != len(self.sources) or any(
            not set(r.source_ids) <= ids for r in self.relations
        ):
            raise ValueError("duplicate or unknown source")
        if self.kind == "LESSON" and not self.conditions:
            raise ValueError("lessons require applicability conditions")
        if self.diagnosis:
            kinds = {s.source_id: s.kind for s in self.sources}
            if (
                self.kind != "LESSON"
                or kinds.get(self.diagnosis.cause_source_id) != "code"
                or kinds.get(self.diagnosis.test_source_id) != "test"
            ):
                raise ValueError("diagnosis requires a lesson with code and test references")
            if plan := self.diagnosis.verification:
                targets = {c.test_source_id for c in plan.checks if c.test_source_id}
                located = {s.source_id for s in self.sources if s.kind == "test" and s.symbol}
                if self.diagnosis.test_source_id not in targets or not targets <= located:
                    raise ValueError("locate each regression test, including the primary one")
        return self


class Applicability(Model):
    channel: Channel
    workspace_id: Id | None = None
    snapshot: Digest | None = None

    @model_validator(mode="after")
    def check_binding(self) -> Self:
        if (self.channel == "main") != (self.workspace_id is None) or (
            self.channel == "exact_code_snapshot"
        ) != (self.snapshot is not None):
            raise ValueError("inconsistent applicability")
        return self


class MemoryRecord(Draft):
    schema_version: Literal[1] = 1
    memory_id: Id
    lifecycle: Lifecycle
    validation_state: Validation
    applicability: Applicability
    storage_tier: Literal["active", "historical"] = "active"
    change_id: Id
    created_at: str
    author: Id
    code_commit: Commit

    @property
    def record_version(self) -> str:
        return digest(self)

    def markdown(self) -> bytes:
        # JSON is a YAML subset. Keep the body byte-for-byte after normalization.
        header = self.model_dump(mode="json", exclude={"body"})
        return b"---\n" + canonical(header) + b"\n---\n" + self.body.encode()

    @classmethod
    def parse(cls, data: bytes) -> Self:
        import json

        header, sep, body = data.removeprefix(b"---\n").partition(b"\n---\n")
        if not sep:
            raise ValueError("missing front matter")
        record = cls.model_validate({**json.loads(header), "body": body.decode()})
        if record.markdown() != data:
            raise ValueError("noncanonical record")
        return record
