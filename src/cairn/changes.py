"""Validated write requests and server-generated durable envelopes."""

from typing import Literal, Self

from pydantic import Field, model_validator

from .models import (
    CodeSnapshot,
    Commit,
    Digest,
    Draft,
    Id,
    Label,
    MemoryRecord,
    Model,
    RelativePath,
    Source,
    Text,
)
from .pages import MAX_CAPTURE_WIKI_SOURCES, OperationReference, WikiChange, WikiResult
from .safety import digest

Action = Literal[
    "create", "revise", "propose_supersession", "deprecate_proposal", "add_relation"
]


class Operation(Model):
    op: Action
    publish_to: Literal["workspace", "main"] = "workspace"
    record: Draft | None = None
    target_id: Id | None = None
    expected_record_version: Digest | None = None

    @model_validator(mode="after")
    def check_shape(self) -> Self:
        create = self.op == "create"
        if create != (self.target_id is None) or create != (
            self.expected_record_version is None
        ):
            raise ValueError("a targeted operation must identify its base record and version")
        if (self.op == "deprecate_proposal") != (self.record is None):
            raise ValueError("supply a complete draft except when retiring a record")
        if self.record and any(r.type == "supersedes" for r in self.record.relations):
            raise ValueError("use propose_supersession for lifecycle changes")
        if self.record:
            # Bound new captures without changing v1 storage or rejecting an
            # existing project just because it has a longer historical list.
            scope = self.record.scope
            if max(len(scope.paths), len(scope.modules), len(scope.concepts)) > 128:
                raise ValueError("at most 128 entries per scope dimension")
        return self


class CheckResult(Model):
    """A client report about one run. It cannot certify a lesson or approve a rule."""

    check_id: Id
    status: Literal["PASSED", "FAILED", "BLOCKED", "NOT_RUN", "NOT_APPLICABLE"]
    note: Label
    evidence_id: Id | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def report_evidence(self) -> Self:
        if (self.status in {"PASSED", "FAILED"}) != bool(self.evidence_id):
            raise ValueError("only executed checks require a test_evidence source ID")
        return self


class LessonReview(Model):
    memory_id: Id
    record_version: Digest
    results: tuple[CheckResult, ...] = Field(default=(), max_length=8)

    @model_validator(mode="after")
    def distinct_results(self) -> Self:
        if len({r.check_id for r in self.results}) != len(self.results):
            raise ValueError("report each check once")
        return self


class ChangeRequest(Model):
    project_id: Id
    workspace_id: Id
    change_id: Id
    idempotency_key: Id
    expected_memory_revision: Commit
    code_snapshot: CodeSnapshot
    summary: Text
    changed_paths: tuple[RelativePath, ...] = Field(default=(), max_length=256)
    test_evidence: tuple[Source, ...] = Field(default=(), max_length=32)
    lesson_reviews: tuple[LessonReview, ...] = Field(
        default=(), max_length=8, exclude_if=lambda v: not v
    )
    operations: tuple[Operation, ...] = Field(default=(), max_length=32)
    noop_reason: Text | None = None
    wiki_changes: tuple[WikiChange, ...] = Field(
        default=(), max_length=32, exclude_if=lambda value: not value
    )

    @model_validator(mode="after")
    def check_closure(self) -> Self:
        if bool(self.operations or self.wiki_changes) == bool(self.noop_reason):
            raise ValueError("submit record or Wiki changes, or a reasoned no-op")
        targets = [o.target_id for o in self.operations if o.target_id]
        if len(targets) != len(set(targets)):
            raise ValueError("target a record only once per change")
        if len({page.page_id for page in self.wiki_changes}) != len(self.wiki_changes):
            raise ValueError("target a Wiki page only once per change")
        if (
            sum(len(ref.source_ids) for page in self.wiki_changes for ref in page.references)
            > MAX_CAPTURE_WIKI_SOURCES
        ):
            raise ValueError("too many source selections in one Wiki capture")
        if any(
            ref.operation_index >= len(self.operations)
            for page in self.wiki_changes
            for ref in page.references
            if isinstance(ref, OperationReference)
        ):
            raise ValueError("Wiki reference points outside the submitted operations")
        if any(s.kind != "test" for s in self.test_evidence):
            raise ValueError("expected test references")
        if self.lesson_reviews:
            if len({r.memory_id for r in self.lesson_reviews}) != len(self.lesson_reviews):
                raise ValueError("review each lesson once")
            if len({s.source_id for s in self.test_evidence}) != len(self.test_evidence):
                raise ValueError("ambiguous test evidence IDs")
        return self


class ReceiptCore(Model):
    receipt_id: Id
    project_id: Id
    workspace_id: Id
    change_id: Id
    key_digest: Digest
    payload_hash: Digest
    code_snapshot: CodeSnapshot
    summary: Text
    changed_paths: tuple[RelativePath, ...]
    test_evidence: tuple[Source, ...]
    test_validation: Literal["client_reported"] = "client_reported"
    lesson_reviews: tuple[LessonReview, ...] = Field(
        default=(), max_length=8, exclude_if=lambda v: not v
    )
    noop_reason: Text | None
    knowledge_effect: Literal["UPDATED", "PROPOSED", "NO_KNOWLEDGE_CHANGE"]
    durability: Literal["COMMITTED"] = "COMMITTED"
    accepted_ids: tuple[Id, ...]
    proposal_ids: tuple[Id, ...]
    trace_id: Id
    created_at: str
    author: Id
    wiki_results: tuple[WikiResult, ...] = Field(
        default=(), max_length=32, exclude_if=lambda value: not value
    )


class ChangeReceipt(ReceiptCore):
    memory_revision: Commit
    projection_status: Literal["READY", "PENDING"]
    index_status: Literal["READY", "PENDING"] = "PENDING"
    archive_due: bool | None = None


class Proposal(Model):
    proposal_id: Id
    project_id: Id
    workspace_id: Id
    base_revision: Commit
    code_snapshot: CodeSnapshot
    action: Action
    publish_to: Literal["workspace", "main"]
    target_id: Id | None
    expected_record_version: Digest | None
    record: MemoryRecord
    state: Literal["pending", "approved", "rejected"] = "pending"

    @property
    def proposal_digest(self) -> str:
        return digest(self)


def receipt_path(key: str) -> str:
    return f"receipts/{digest(key)}.json"


def proposal_path(proposal_id: str) -> str:
    from .safety import checked_id

    return f"proposals/{checked_id(proposal_id)}.json"
