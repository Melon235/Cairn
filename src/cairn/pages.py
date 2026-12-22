"""Versioned workspace explanations and their verified evidence links."""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from functools import cache
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator

from .code import source_digest, source_digests
from .errors import CairnError, require
from .models import Commit, Digest, Id, Label, MemoryRecord, Model, Scope, Source, Text
from .safety import canonical, checked_id, digest, scan

WikiKind = Literal["overview", "concept", "module", "workflow", "decision", "lesson"]
PublicationStatus = Literal["PUBLISHED", "PENDING"]
MAX_PAGE_SOURCES = 32
MAX_CAPTURE_WIKI_SOURCES = 64
MAX_WIKI_BODY_BYTES = 64 * 1024
MAX_WIKI_PAGE_BYTES = 128 * 1024


class WikiSection(Model):
    section_id: Id
    title: Label
    body: Text


class _SourceSelection(Model):
    source_ids: tuple[Id, ...] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def check_sources(self) -> Self:
        if len(set(self.source_ids)) != len(self.source_ids):
            raise ValueError("duplicate source ID")
        return self


class RecordReference(_SourceSelection):
    memory_id: Id
    record_version: Digest


class OperationReference(_SourceSelection):
    operation_index: int = Field(strict=True, ge=0, lt=32)


class ProposalReference(_SourceSelection):
    proposal_id: Id


WikiReference = RecordReference | OperationReference | ProposalReference


class ResolvedReference(Model):
    memory_id: Id
    record_version: Digest
    sources: tuple[Source, ...] = Field(min_length=1, max_length=32)
    proposal_id: Id | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def check_sources(self) -> Self:
        if len({source.source_id for source in self.sources}) != len(self.sources):
            raise ValueError("duplicate source ID")
        return self


class _PageContent(Model):
    page_id: Id
    title: Label
    kind: WikiKind
    scope: Scope
    sections: tuple[WikiSection, ...] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def check_content(self) -> Self:
        if len({section.section_id for section in self.sections}) != len(self.sections):
            raise ValueError("duplicate section ID")
        scope = self.scope
        if max(len(scope.paths), len(scope.modules), len(scope.concepts)) > 128:
            raise ValueError("at most 128 entries per scope dimension")
        if (
            sum(len(section.body.encode("utf-8")) for section in self.sections)
            > MAX_WIKI_BODY_BYTES
        ):
            raise ValueError("Wiki page body exceeds 64 KiB")
        return self


class WikiChange(_PageContent):
    op: Literal["create", "update"]
    expected_page_version: Digest | None = None
    references: tuple[WikiReference, ...] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def check_operation(self) -> Self:
        if (self.op == "update") != (self.expected_page_version is not None):
            raise ValueError("supply the latest page version on update")
        targets = {
            reference.model_dump_json(exclude={"source_ids", "record_version"})
            for reference in self.references
        }
        if len(targets) != len(self.references):
            raise ValueError("duplicate Wiki reference")
        if sum(len(ref.source_ids) for ref in self.references) > MAX_PAGE_SOURCES:
            raise ValueError("too many source selections for one Wiki page")
        return self


class WikiPage(_PageContent):
    schema_version: Literal[1] = 1
    project_id: Id
    workspace_id: Id
    references: tuple[ResolvedReference, ...] = Field(min_length=1, max_length=32)
    publication_status: PublicationStatus
    change_id: Id
    author: Id
    created_at: str
    code_commit: Commit

    @model_validator(mode="after")
    def check_dependencies(self) -> Self:
        targets = {(ref.memory_id, ref.proposal_id) for ref in self.references}
        pending = any(ref.proposal_id is not None for ref in self.references)
        if len(targets) != len(self.references):
            raise ValueError("duplicate resolved Wiki reference")
        if (self.publication_status == "PENDING") != pending:
            raise ValueError("publication status must match proposal dependencies")
        if any(src.repo != self.project_id for ref in self.references for src in ref.sources):
            raise ValueError("source project mismatch")
        if sum(len(ref.sources) for ref in self.references) > MAX_PAGE_SOURCES:
            raise ValueError("too many sources for one Wiki page")
        if len(canonical(self)) > MAX_WIKI_PAGE_BYTES:
            raise ValueError("Wiki page with sources exceeds 128 KiB")
        return self

    @property
    def page_version(self) -> str:
        return digest(self)


class WikiState(Model):
    latest: WikiPage
    published: WikiPage | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def check_retained_page(self) -> Self:
        latest, published = self.latest, self.published
        if published is not None and (
            latest.publication_status != "PENDING"
            or published.publication_status != "PUBLISHED"
            or (latest.project_id, latest.workspace_id, latest.page_id)
            != (published.project_id, published.workspace_id, published.page_id)
        ):
            raise ValueError("invalid retained published page")
        return self

    @property
    def published_page(self) -> WikiPage | None:
        return self.latest if self.latest.publication_status == "PUBLISHED" else self.published


class WikiResult(Model):
    page_id: Id
    page_version: Digest
    publication_status: PublicationStatus
    index_status: Literal["NOT_INDEXED"] = "NOT_INDEXED"


class WikiGet(Model):
    page_id: Id
    section_id: Id | None = None
    page_version: Digest | None = None
    view: Literal["published", "latest"] = "published"


def page_path(workspace_id: str, page_id: str) -> str:
    return f"channels/workspaces/{checked_id(workspace_id)}/wiki/{checked_id(page_id)}.json"


def parse_page(path: str, data: bytes, project_id: str) -> WikiState:
    """Validate an authoritative page file before deriving or serving a view."""
    try:
        require(len(data) <= 2 * MAX_WIKI_PAGE_BYTES + 32, "MEMORY_NOT_READY")
        state = WikiState.model_validate_json(data)
        require(
            state.latest.project_id == project_id
            and page_path(state.latest.workspace_id, state.latest.page_id) == path
            and canonical(state) == data,
            "MEMORY_NOT_READY",
        )
        scan(data)
    except (CairnError, ValueError):
        raise CairnError("MEMORY_NOT_READY") from None
    return state


def source_checker(
    repo: Path, project_id: str, head: str, *, sources: Iterable[Source] = ()
) -> Callable[[Source], bool]:
    # Request-local cache only. Both the cited commit and current head must
    # independently resolve to the expected regular file and SHA-256.
    groups: dict[str, set[str]] = defaultdict(set)
    for src in sources:
        if src.repo == project_id:
            groups[src.code_commit].add(src.path)
            groups[head].add(src.path)
    prefetched: dict[tuple[str, str], str | None] = {}
    for oid, paths in groups.items():
        if len(paths) < 8:
            continue
        try:
            values = source_digests(repo, oid, paths)
        except CairnError:
            # A failed batch never vouches for a source. Verify individually.
            continue
        prefetched.update({(oid, name): values.get(name) for name in paths})

    @cache
    def content_at(commit: str, path: str) -> str | None:
        if (commit, path) in prefetched:
            return prefetched[commit, path]
        try:
            return source_digest(repo, commit, path)
        except CairnError:
            return None

    def matches(source: Source) -> bool:
        return (
            source.repo == project_id
            and content_at(source.code_commit, source.path) == source.content_sha256
            and content_at(head, source.path) == source.content_sha256
        )

    return matches


def page_is_current(
    page: WikiPage,
    records: Mapping[str, MemoryRecord],
    source_matches: Callable[[Source], bool],
) -> bool:
    if page.publication_status != "PUBLISHED":
        return False
    for reference in page.references:
        record = records.get(reference.memory_id)
        if record is None or record.record_version != reference.record_version:
            return False
        registered = set(record.sources)
        if not all(
            source in registered and source_matches(source) for source in reference.sources
        ):
            return False
    return True
