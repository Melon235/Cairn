"""Validated write requests and server-generated durable envelopes."""

from typing import Literal, Self

from pydantic import Field, model_validator

from .models import (
    CodeSnapshot,
    Commit,
    Digest,
    Draft,
    Id,
    MemoryRecord,
    Model,
    RelativePath,
    Source,
    Text,
)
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
    operations: tuple[Operation, ...] = Field(default=(), max_length=32)
    noop_reason: Text | None = None

    @model_validator(mode="after")
    def check_closure(self) -> Self:
        if bool(self.operations) == bool(self.noop_reason):
            raise ValueError("submit operations or a reasoned no-op")
        targets = [o.target_id for o in self.operations if o.target_id]
        if len(targets) != len(set(targets)):
            raise ValueError("target a record only once per change")
        if any(s.kind != "test" for s in self.test_evidence):
            raise ValueError("expected test references")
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
    noop_reason: Text | None
    knowledge_effect: Literal["UPDATED", "PROPOSED", "NO_KNOWLEDGE_CHANGE"]
    durability: Literal["COMMITTED"] = "COMMITTED"
    accepted_ids: tuple[Id, ...]
    proposal_ids: tuple[Id, ...]
    trace_id: Id
    created_at: str
    author: Id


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
