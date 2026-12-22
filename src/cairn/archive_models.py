"""Archive identity, externally configured schedule and immutable format."""

import os
from datetime import UTC, datetime
from typing import Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator, model_validator

from .errors import CairnError
from .models import Commit, Digest, Id, Model, RelativePath, Source, WorkspaceBinding
from .safety import digest


class ArchivePolicy(Model):
    days: int = Field(default=7, ge=1, le=3650)
    closures: int = Field(default=30, ge=1, le=1000000)
    timezone: str = "UTC"
    auto_delete: Literal[False] = False

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("unknown timezone") from exc
        return value

    @classmethod
    def configured(cls) -> Self:
        try:
            return cls(
                days=int(os.getenv("CAIRN_ARCHIVE_DAYS", "7")),
                closures=int(os.getenv("CAIRN_ARCHIVE_CLOSURES", "30")),
                timezone=os.getenv("CAIRN_ARCHIVE_TIMEZONE", "UTC"),
            )
        except ValueError:
            raise CairnError("INVALID_REQUEST") from None


class Pin(Model):
    schema_version: Literal[1] = 1
    project_id: Id
    cutoff_memory_revision: Commit
    created_at: str
    closure_count: int = Field(ge=0)
    policy: ArchivePolicy

    @property
    def identifier(self) -> str:
        return "arc-" + digest(
            [
                self.project_id,
                self.cutoff_memory_revision,
                self.schema_version,
                digest(self.policy),
            ]
        )

    @model_validator(mode="after")
    def utc(self) -> Self:
        value = datetime.fromisoformat(self.created_at)
        if value.tzinfo is None or value.utcoffset() != UTC.utcoffset(None):
            raise ValueError("expected UTC time")
        return self


class FileEntry(Model):
    path: RelativePath
    sha256: Digest
    bytes: int = Field(ge=0)


class ArchiveManifest(Pin):
    archive_id: Id
    snapshot_kind: Literal["full_project_memory"] = "full_project_memory"
    channels: tuple[str, ...]
    workspaces: tuple[WorkspaceBinding, ...]
    code_commits: tuple[Commit, ...]
    external_references: tuple[Source, ...]
    objects: tuple[FileEntry, ...]
    git_objects: dict[Commit, Digest]
    policy_fingerprint: Digest
    software_versions: dict[str, str]
    verification_report: Literal["verification.json"] = "verification.json"
    coverage: dict[str, str]
    restore_limitations: tuple[str, ...]


class Verification(Model):
    archive_id: Id
    cutoff_memory_revision: Commit
    status: Literal["VERIFIED"] = "VERIFIED"
    snapshot_sha256: Digest
    git_objects: int
    files: int
    workspaces: int
    receipts: int
    proposals: int
    source_references: int
    relations: int
    record_sets: dict[str, Digest]
    golden_queries: dict[str, Digest]
    edges_sha256: Digest
    receipts_sha256: Digest
    wiki_pages: int | None = Field(default=None, ge=1, exclude_if=lambda v: v is None)
    projection: Literal["REBUILT_AND_COMPARED"] = "REBUILT_AND_COMPARED"
    semantic_index: Literal["REBUILD_REQUIRED"] = "REBUILD_REQUIRED"
    code_compatibility: Literal["RECHECK_ON_BIND"] = "RECHECK_ON_BIND"
