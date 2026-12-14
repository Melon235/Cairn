"""Deterministic rule selection, bounded presentation and snapshot-tied queries."""

import hmac
import os
import secrets
from typing import Any, Literal
from uuid import uuid4

from pydantic import Field

from .code import source_digest
from .errors import CairnError, require
from .evidence import AtlasEvidence, Evidence, EvidenceRetrievalPort, TrustedRetrievalScope
from .models import (
    MANDATORY,
    CodeSnapshot,
    Commit,
    Digest,
    Id,
    Kind,
    Label,
    MemoryRecord,
    Model,
    RelativePath,
    Scope,
    Text,
)
from .relations import RelationFilter, expand, neighbors
from .safety import atomic_write, canonical, digest, safe_path
from .scopes import path_matches as path_matches
from .service import MemoryService, Snapshot
from .views import fingerprint
from .wiki import Wiki

Item = dict[str, Any]


class TaskScope(Model):
    paths: tuple[RelativePath, ...] = Field(default=(), max_length=128)
    modules: tuple[Label, ...] = Field(default=(), max_length=128)
    concepts: tuple[Label, ...] = Field(default=(), max_length=128)


class ContextRequest(Model):
    task: Text
    phase: Literal["plan", "implement", "review"]
    scope: TaskScope = TaskScope()
    code_snapshot: CodeSnapshot | None = None
    token_budget: int = Field(default=6000, ge=1, le=100000, strict=True)
    include_proposals: bool = False


class MemoryQuery(Model):
    kinds: tuple[Kind, ...] = Field(default=(), max_length=6)
    scope: TaskScope | None = None
    mandatory_only: bool = False
    relation: RelationFilter | None = None
    limit: int = Field(default=20, ge=1, le=50, strict=True)
    cursor: str | None = Field(default=None, max_length=128)


class GetRequest(Model):
    memory_id: Id
    record_version: Digest | None = None


class Coverage(Model):
    complete: bool
    mandatory_count: int
    mandatory_omitted: int
    omitted: int
    unresolved_scope_count: int
    relation_omitted: int = 0
    mandatory_query: Item | None = None


class Budget(Model):
    requested: int
    used: int
    token_count_is_estimate: Literal[True] = True
    method: Literal["utf8_bytes_compact_json"] = "utf8_bytes_compact_json"
    metadata_overflow: bool = False


class ContextPack(Model):
    request_id: Id
    trace_id: Id
    project_id: Id
    workspace_id: Id
    code_snapshot: CodeSnapshot
    memory_revision: Commit
    committed_memory_revision: Commit
    projected_memory_revision: Commit
    indexed_memory_revision: Commit | None
    applicability_status: str
    mandatory_constraints: list[Item]
    decisions: list[Item]
    implementation_facts: list[Item]
    lessons: list[Item]
    concepts: list[Item]
    supporting_documents: list[Item]
    related_implementations_and_tests: list[Item]
    navigation: list[Item]
    proposals: list[Item]
    conflicts: list[Item]
    stale_references: list[Item]
    coverage: Coverage
    retrieval_mode: str
    degradation_reasons: list[str]
    budget: Budget
    error_code: str | None = None
    safe_message: str | None = None
    retryable: bool | None = None
    trust: Literal["untrusted_evidence"] = "untrusted_evidence"


def match(scope: Scope, task: TaskScope | None) -> bool | None:
    """Any hit suffices. Exclusion requires every declared dimension to be known."""
    if task is None or not any((scope.paths, scope.concepts, scope.modules)):
        return True
    if (
        set(scope.modules).intersection(task.modules)
        or set(scope.concepts).intersection(task.concepts)
        or any(path_matches(p, pat) for p in task.paths for pat in scope.paths)
    ):
        return True
    if (
        (scope.paths and not task.paths)
        or (scope.modules and not task.modules)
        or (scope.concepts and not task.concepts)
    ):
        return None
    return False


def item(record: MemoryRecord) -> Item:
    return {**record.model_dump(mode="json"), "record_version": record.record_version}


def _budget(pack: Item) -> int:
    """Include the counter itself. Iteration stabilizes once its decimal width does."""
    budget = pack["budget"]
    budget["used"] = 0
    for _ in range(8):
        size = len(canonical(pack))
        if budget["used"] == size:
            return size
        budget["used"] = size
    raise CairnError("MEMORY_NOT_READY")


class QueryService:
    def __init__(self, service: MemoryService, evidence: EvidenceRetrievalPort | None = None):
        self.service = service
        self.bound = service.bound
        self.evidence = evidence or AtlasEvidence(service.db)
        self.relations = os.getenv("CAIRN_RELATIONS") == "1"
        self.wiki = os.getenv("CAIRN_WIKI") == "1"

    def _key(self) -> bytes:
        path = safe_path(self.service.store.directory / "cursor.key")
        if not path.exists():
            try:
                atomic_write(path, secrets.token_bytes(32), create=True)
            except FileExistsError:
                pass
        key = path.read_bytes()
        require(len(key) == 32 and not path.stat().st_mode & 0o077)
        return key

    def _cursor(self, state: Snapshot, query: MemoryQuery, offset: int) -> str:
        data = canonical(
            [
                self.bound.project_id,
                self.bound.workspace_id,
                state.revision,
                state.code.fingerprint,
                fingerprint(state.view.records),
                digest(query.model_dump(exclude={"cursor"})),
                offset,
            ]
        )
        return str(offset) + "." + hmac.digest(self._key(), data, "sha256").hex()

    def _offset(self, state: Snapshot, query: MemoryQuery) -> int:
        if query.cursor is None:
            return 0
        raw = query.cursor.partition(".")[0]
        require(query.cursor.isascii() and raw.isdigit() and len(raw) <= 12, "CURSOR_EXPIRED")
        offset = int(raw)
        require(
            hmac.compare_digest(query.cursor, self._cursor(state, query, offset)),
            "CURSOR_EXPIRED",
        )
        return offset

    def get(self, req: GetRequest) -> Item:
        state = self.service.read()
        record = state.view.applicable(state.code).get(req.memory_id)
        if not record:
            raise CairnError("NOT_FOUND")
        require(req.record_version in {None, record.record_version}, "REVISION_CONFLICT")
        return {
            "memory_revision": state.revision,
            "record": item(record),
            "trust": "untrusted_evidence",
        }

    def query(self, req: MemoryQuery) -> Item:
        state = self.service.read()
        offset = self._offset(state, req)
        records = state.view.applicable(state.code)
        metadata: Item = {}
        if req.relation:
            require(self.relations, "NOT_IMPLEMENTED")
            anchor_id = req.relation.anchor_id
            historical = req.relation.edge == "supersedes"
            anchor = (state.view.records if historical else records).get(anchor_id)
            require(anchor and match(anchor.scope, req.scope), "NOT_FOUND")
            links = self.service.db.links(state.revision, state.view.records)
            ids, hops = neighbors(links, req.relation)
            records = {i: r for i, r in records.items() if i in ids}
            metadata["relation_hops"] = hops
        matches = {
            i: match(r.scope, req.scope)
            for i, r in records.items()
            if (not req.kinds or r.kind in req.kinds)
            and (not req.mandatory_only or r.kind in MANDATORY)
        }
        hits = sorted(i for i, selected in matches.items() if selected)
        unresolved = sum(v is None for v in matches.values())
        end = offset + req.limit
        return {
            "memory_revision": state.revision,
            "total_count": len(hits),
            "items": [item(records[i]) for i in hits[offset:end]],
            "next_cursor": self._cursor(state, req, end) if end < len(hits) else None,
            "complete": end >= len(hits) and not unresolved,
            "unresolved_scope_count": unresolved,
            **metadata,
            "trust": "untrusted_evidence",
        }

    def _stale(self, state: Snapshot, records: list[MemoryRecord]) -> list[Item]:
        result: list[Item] = []
        checked: dict[str, str | None] = {}
        for record in records:
            for source in record.sources:
                if source.code_commit == state.code.head_commit:
                    continue
                if source.path not in checked:
                    try:
                        checked[source.path] = source_digest(
                            self.bound.repo, state.code.head_commit, source.path
                        )
                    except CairnError as error:
                        if error.code != "SOURCE_UNVERIFIED":
                            raise
                        checked[source.path] = None
                if checked[source.path] != source.content_sha256:
                    result.append(
                        {
                            "memory_id": record.memory_id,
                            "source_id": source.source_id,
                            "reason": "SOURCE_MOVED_OR_CHANGED",
                        }
                    )
        return result

    def context(self, req: ContextRequest) -> ContextPack:
        state = self.service.read()
        if req.code_snapshot:
            require(
                req.code_snapshot.fingerprint == state.code.fingerprint, "VERSION_UNRESOLVED"
            )
        active = state.view.applicable(state.code)
        matched = []
        unresolved = 0
        for mid in sorted(active):
            record = active[mid]
            applies = match(record.scope, req.scope)
            if applies:
                matched.append(record)
            elif applies is None and record.kind in MANDATORY:
                unresolved += 1
        rules = [r for r in matched if r.kind in MANDATORY]
        cursor_query = MemoryQuery(mandatory_only=True, scope=req.scope)
        fields = (
            "mandatory_constraints",
            "conflicts",
            "stale_references",
            "decisions",
            "implementation_facts",
            "lessons",
            "concepts",
            "supporting_documents",
            "related_implementations_and_tests",
            "proposals",
            "navigation",
        )
        candidates: dict[str, list[Item]] = {name: [] for name in fields}
        candidates["mandatory_constraints"] = [item(r) for r in rules]
        candidates["stale_references"] = self._stale(state, matched)
        for kind, field in (
            ("ARCHITECTURE_DECISION", "decisions"),
            ("IMPLEMENTATION_FACT", "implementation_facts"),
            ("LESSON", "lessons"),
            ("DOMAIN_CONCEPT", "concepts"),
        ):
            candidates[field] = [item(r) for r in matched if r.kind == kind]
        alternatives: dict[str, list[str]] = {}
        matched_ids = {r.memory_id for r in matched}
        for prop in state.view.proposals.values():
            if prop.target_id and (
                prop.target_id in matched_ids or match(prop.record.scope, req.scope)
            ):
                target_record = active.get(prop.target_id)
                if (
                    not target_record
                    or target_record.record_version != prop.expected_record_version
                ):
                    candidates["conflicts"].append(
                        {
                            "target_id": prop.target_id,
                            "proposal_id": prop.proposal_id,
                            "reason": "STALE_PROPOSAL_BASE",
                        }
                    )
                else:
                    alternatives.setdefault(prop.target_id, []).append(prop.proposal_id)
        for target, proposals in alternatives.items():
            if len(proposals) > 1:
                candidates["conflicts"].append(
                    {
                        "target_id": target,
                        "proposal_ids": sorted(proposals),
                        "reason": "PENDING_ALTERNATIVES",
                    }
                )
        if req.include_proposals:
            for prop in state.view.proposals.values():
                if match(prop.record.scope, req.scope):
                    candidates["proposals"].append(
                        {
                            "proposal_id": prop.proposal_id,
                            "action": prop.action,
                            "record": item(prop.record),
                            "effective": False,
                        }
                    )
        scope = TrustedRetrievalScope(state.revision, fingerprint(active), tuple(matched))
        result = self.evidence.retrieve(req.task, scope)
        rank: dict[str, int] = {}
        for doc in result.documents:
            rank.setdefault(doc["memory_id"], len(rank))
        omitted = 0
        if self.relations:
            links = self.service.db.links(state.revision, state.view.records)
            related, omitted = expand(
                links,
                {r.memory_id: r for r in matched},
                [r.memory_id for r in rules] + list(rank),
            )
            candidates["related_implementations_and_tests"] = related
            rank = {
                mid: i
                for i, mid in enumerate(
                    dict.fromkeys([entry["memory_id"] for entry in related] + list(rank))
                )
            }
        wiki_error = None
        if self.wiki:
            pages, wiki_error = Wiki(self.service).load(state)
            candidates["navigation"] = [row for row in pages if row["memory_id"] in matched_ids]
        # A failed retrieval may take just as long as a successful one. Do not
        # certify an old rule as current after a concurrent revocation or edit.
        current = self.service.read()
        require(current.revision == state.revision, "REVISION_CONFLICT")
        require(current.code.fingerprint == state.code.fingerprint, "VERSION_UNRESOLVED")
        # Preserve the hard-rule order and priority between groups. Within
        # optional groups, prefer the first occurrence in the local ranking.
        for group in ("decisions", "implementation_facts", "lessons", "concepts"):
            candidates[group].sort(key=lambda entry: rank.get(entry["memory_id"], len(rank)))
        candidates["supporting_documents"] = list(result.documents)
        return self._pack(
            req, state, candidates, unresolved, cursor_query, result, omitted, wiki_error
        )

    def _pack(
        self,
        req: ContextRequest,
        state: Snapshot,
        candidates: dict[str, list[Item]],
        unresolved: int,
        query: MemoryQuery,
        result: Evidence,
        omitted_links: int,
        wiki_error: str | None,
    ) -> ContextPack:
        total = sum(len(items) for items in candidates.values()) + omitted_links
        mandatory = len(candidates["mandatory_constraints"])
        coverage = Coverage(
            complete=not unresolved,
            mandatory_count=mandatory,
            mandatory_omitted=0,
            omitted=0,
            unresolved_scope_count=unresolved,
            relation_omitted=len(candidates["related_implementations_and_tests"])
            + omitted_links,
        ).model_dump()
        pack: Item = {
            "request_id": uuid4().hex,
            "trace_id": uuid4().hex,
            "project_id": self.bound.project_id,
            "workspace_id": self.bound.workspace_id,
            "code_snapshot": state.code.model_dump(),
            "memory_revision": state.revision,
            "committed_memory_revision": state.revision,
            "projected_memory_revision": state.revision,
            "indexed_memory_revision": result.indexed_revision,
            "applicability_status": "SCOPE_UNRESOLVED" if unresolved else "CURRENT",
            "retrieval_mode": result.mode,
            "degradation_reasons": list(result.reasons) + ([wiki_error] if wiki_error else []),
            "coverage": coverage,
            "budget": Budget(requested=req.token_budget, used=0).model_dump(),
            "trust": "untrusted_evidence",
            "error_code": None,
            "safe_message": None,
            "retryable": None,
            **{field: [] for field in candidates},
        }
        remaining = total
        included: set[tuple[str, str]] = set()
        for field, items in candidates.items():
            for value in items:
                # A child or parent excerpt must not outlive a budgeted-out
                # record's full conditions, exceptions or validation status.
                if (
                    field
                    in {
                        "supporting_documents",
                        "related_implementations_and_tests",
                        "navigation",
                    }
                    and (value["memory_id"], value["record_version"]) not in included
                ):
                    continue
                if (
                    field == "related_implementations_and_tests"
                    and (value["anchor_id"], value["anchor_version"]) not in included
                ):
                    continue
                pack[field].append(value)
                coverage.update(
                    omitted=remaining - 1, complete=not (remaining - 1 or unresolved)
                )
                if _budget(pack) > req.token_budget:
                    pack[field].pop()
                    if field == "mandatory_constraints":
                        # Restart at the first rule. No partial or ambiguous hand-off.
                        pack[field] = []
                        query_data = query.model_dump(mode="json")
                        query_data["cursor"] = self._cursor(state, query, 0)
                        coverage.update(
                            mandatory_omitted=mandatory,
                            mandatory_query=query_data,
                            complete=False,
                            omitted=total,
                        )
                        pack.update(CairnError("MANDATORY_CONTEXT_OVERFLOW").public())
                        return self._finalize(pack, req.token_budget)
                    continue
                if field in {
                    "mandatory_constraints",
                    "decisions",
                    "implementation_facts",
                    "lessons",
                    "concepts",
                }:
                    included.add((value["memory_id"], value["record_version"]))
                if field == "related_implementations_and_tests":
                    coverage["relation_omitted"] -= 1
                remaining -= 1
        coverage.update(omitted=remaining, complete=not (remaining or unresolved))
        return self._finalize(pack, req.token_budget)

    @staticmethod
    def _finalize(pack: Item, limit: int) -> ContextPack:
        if _budget(pack) > limit:
            pack["budget"]["metadata_overflow"] = True
            pack["coverage"]["complete"] = False
            _budget(pack)
        return ContextPack.model_validate(pack)
