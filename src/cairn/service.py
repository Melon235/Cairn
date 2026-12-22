"""Shared application service for administrator CLI and limited MCP handlers."""

from dataclasses import dataclass
from typing import Any

import psycopg

from .binding import Binding, binding_name
from .changes import ChangeReceipt, ChangeRequest, Proposal, ReceiptCore, receipt_path
from .code import snapshot
from .db import Connection, Database
from .errors import CairnError, require
from .evidence import index_status, page_index_status
from .git import ancestor
from .index_view import IndexView, index_view
from .models import CodeSnapshot
from .mutations import capture_files, reviewed_files
from .pages import WikiGet, WikiState, page_is_current, parse_page, source_checker
from .safety import canonical, checked_id, digest
from .schedule import due_hint
from .store import Failpoint, is_wiki_path, no_fault
from .views import (
    MAIN,
    Files,
    View,
    all_views,
    channel_records,
    fingerprint,
    materialize,
    prefix,
    receipts,
)


@dataclass(frozen=True)
class Snapshot:
    revision: str
    code: CodeSnapshot
    files: Files
    view: View
    wiki: dict[str, WikiState]


def _wiki_summary(state: Snapshot, view: IndexView | None) -> dict[str, Any]:
    """Route maintenance to a bounded list of affected page IDs, without copying text."""
    rows = []
    for page_id, state_page in state.wiki.items():
        published = state_page.published_page
        reasons = []
        if view is None:
            reasons.append("REBASE_REQUIRED")
        elif published and page_id not in view.pages:
            reasons.append("SOURCE_OR_RECORD_CHANGED")
        if state_page.latest.publication_status == "PENDING":
            reasons.append("PENDING_REFERENCES")
        rows.append(
            {
                "page_id": page_id,
                "kind": state_page.latest.kind,
                "latest_page_version": state_page.latest.page_version,
                "published_page_version": published.page_version if published else None,
                "review_reasons": reasons,
            }
        )
    rows.sort(key=lambda row: (not row["review_reasons"], str(row["page_id"])))
    return {
        "total": len(rows),
        "needs_review": sum(bool(row["review_reasons"]) for row in rows),
        "items": rows[:32],
        "truncated": len(rows) > 32,
    }


class MemoryService:
    def __init__(self, bound: Binding, *, dsn: str | None = None, fault: Failpoint = no_fault):
        self.bound = bound
        self.store = bound.store
        self.db = Database(bound, dsn)
        self.fault = fault

    def _snapshot(self, revision: str, files: Files) -> Snapshot:
        # Bind and materialize the exact same immutable tree. The ancestry check
        # below uses the HEAD actually captured by snapshot, not an earlier read.
        ws = self.bound._workspace_at(revision, files, check_code=False)
        code = snapshot(self.bound.repo)
        ancestor(self.bound.repo, ws.base_code_commit, code.head_commit)
        view = materialize(self.store, files, ws)
        for anchor in {
            r.code_commit
            for r in view.records.values()
            if r.applicability.channel != "exact_code_snapshot"
        }:
            ancestor(self.bound.repo, anchor, code.head_commit)
        wiki = {}
        for name, data in files.items():
            if is_wiki_path(name) and name.startswith(prefix(ws.workspace_id) + "/"):
                page = parse_page(name, data, self.bound.project_id)
                wiki[page.latest.page_id] = page
        return Snapshot(revision, code, files, view, wiki)

    def status(self) -> dict[str, Any]:
        with self.store.lock():
            rev = self.store.head()
            state = self._snapshot(rev, self.store.read(rev))
            reasons = []
            projected = None
            try:
                with self.db.connection() as conn:
                    projected = self.db.watermark(conn)
            except CairnError:
                reasons.append("MEMORY_NOT_READY")
            if projected != rev:
                reasons.append("PROJECTION_PENDING")
            view = None if state.view.stale_main else index_view(self.bound, state)
            indexed, lag = (
                index_status(self.db, rev, view.fingerprint if view else None)
                if projected
                else (None, ["INDEX_UNAVAILABLE"])
            )
            return {
                "project_id": self.bound.project_id,
                "workspace_id": self.bound.workspace_id,
                "workspace": state.view.base.model_dump(),
                "memory_revision": rev,
                "committed_memory_revision": rev,
                "projected_memory_revision": projected,
                "indexed_memory_revision": indexed,
                "archive_due": due_hint(self.db, state.files)
                if "MEMORY_NOT_READY" not in reasons
                else None,
                "code_snapshot": state.code.model_dump(),
                "applicability_status": "REBASE_REQUIRED"
                if state.view.stale_main
                else "CURRENT",
                "degradation_reasons": reasons + lag,
                "wiki": _wiki_summary(state, view),
            }

    def repair(self) -> str:
        with self.db.locked() as conn:
            revision = self.store.head()
            self.bound.workspace(revision, check_code=False)
            self.db.project(conn, revision, self.store.read(revision), force=True)
            return revision

    def read(self) -> Snapshot:
        with self.db.locked() as conn:
            return self._read(conn)

    def _read(self, conn: Connection) -> Snapshot:
        rev = self.store.head()
        files = self.store.read(rev)
        state = self._snapshot(rev, files)
        require(not state.view.stale_main, "REBASE_REQUIRED")
        self.db.project(conn, rev, files)
        projected = self.db.records(conn, "ws/" + self.bound.workspace_id, rev)
        require(fingerprint(state.view.records) == fingerprint(projected), "MEMORY_NOT_READY")
        pages = self.db.wiki_states(conn, self.bound.workspace_id, rev)
        require(state.wiki == pages, "MEMORY_NOT_READY")
        return Snapshot(
            rev,
            state.code,
            files,
            View(projected, state.view.proposals, state.view.base, False),
            pages,
        )

    def wiki_get(self, req: WikiGet) -> dict[str, Any]:
        with self.db.locked() as conn:
            state = self._read(conn)
            wiki = state.wiki.get(req.page_id)
            if wiki is None:
                raise CairnError("NOT_FOUND")
            page = wiki.latest if req.view == "latest" else wiki.published_page
            if page is None:
                raise CairnError("NOT_FOUND")
            page_version = page.page_version
            require(req.page_version in {None, page_version}, "REVISION_CONFLICT")
            sections = [
                section.model_dump(mode="json")
                for section in page.sections
                if req.section_id in {None, section.section_id}
            ]
            require(sections, "NOT_FOUND")
            records = state.view.applicable(state.code)
            matches = source_checker(
                self.bound.repo, self.bound.project_id, state.code.head_commit
            )
            current = page_is_current(page, records, matches)
            # A selected source may be unchanged even when a different source
            # of the same record now prevents joint semantic retrieval.
            eligible = current and all(
                matches(src)
                for ref in page.references
                for src in records[ref.memory_id].sources
            )
            indexed = (
                page_index_status(self.db, state.revision, page) if eligible else "NOT_INDEXED"
            )
            require(
                snapshot(self.bound.repo).fingerprint == state.code.fingerprint,
                "VERSION_UNRESOLVED",
            )
            require(req.view == "latest" or current, "WIKI_STALE")
            return {
                "memory_revision": state.revision,
                "page": {
                    **page.model_dump(mode="json", exclude={"sections"}),
                    "sections": sections,
                    "page_version": page_version,
                },
                "latest_page_version": wiki.latest.page_version,
                "current": current,
                "authority": False,
                "trust": "untrusted_evidence",
                "index_status": indexed,
            }

    def _receipt(self, core: ReceiptCore, revision: str, ready: bool) -> ChangeReceipt:
        indexed = False
        if ready:
            from .atlas import configured

            if configured():
                try:
                    current = self.store.head()
                    state = self._snapshot(current, self.store.read(current))
                    _, reasons = index_status(
                        self.db, current, index_view(self.bound, state).fingerprint
                    )
                    indexed = not reasons
                except CairnError:
                    pass
        return ChangeReceipt(
            **core.model_dump(),
            memory_revision=revision,
            projection_status="READY" if ready else "PENDING",
            index_status="READY" if indexed else "PENDING",
            archive_due=due_hint(self.db, self.store.read(self.store.head()))
            if ready
            else None,
        )

    def _lookup(self, files: Files, revision: str, key: str) -> tuple[ReceiptCore, str]:
        name = receipt_path(checked_id(key))
        require(name in files, "NOT_FOUND")
        receipt = ReceiptCore.model_validate_json(files[name])
        require(
            receipt.workspace_id == self.bound.workspace_id
            and receipt.project_id == self.bound.project_id
        )
        require(receipt.key_digest == digest(key), "MEMORY_NOT_READY")
        return receipt, self.store.introduced(revision, name)

    def change_get(self, key: str) -> ChangeReceipt:
        with self.store.lock():
            rev = self.store.head()
            self.bound.workspace(rev, check_code=False)
            receipt, intro = self._lookup(self.store.read(rev), rev, key)
            try:
                with self.db.connection() as conn:
                    ready = self.db.watermark(conn) == rev
            except CairnError:
                ready = False
            return self._receipt(receipt, intro, ready)

    def check_closure(self, key: str, change_id: str) -> dict[str, str]:
        """Check the durable receipt against the working copy at check time."""
        receipt = self.change_get(key)
        require(receipt.change_id == checked_id(change_id), "REVISION_CONFLICT")
        current = snapshot(self.bound.repo)
        require(receipt.code_snapshot.fingerprint == current.fingerprint, "VERSION_UNRESOLVED")
        return {
            "memory_closure": receipt.durability,
            "change_id": receipt.change_id,
            "receipt_id": receipt.receipt_id,
            "memory_revision": receipt.memory_revision,
            "knowledge_effect": receipt.knowledge_effect,
            "code_fingerprint": current.fingerprint,
            "projection_status": receipt.projection_status,
            "index_status": receipt.index_status,
        }

    def _publish(self, conn: Connection, state: Snapshot, changes: Files) -> tuple[str, bool]:
        merged = {**state.files, **changes}
        all_views(self.store, merged)  # Check the entire transaction, including relations.
        require(
            snapshot(self.bound.repo).fingerprint == state.code.fingerprint,
            "VERSION_UNRESOLVED",
        )
        revision = self.store.publish(state.revision, changes, self.fault)
        try:
            self.db.project(conn, revision, merged, fault=self.fault)
        except psycopg.Error:
            return revision, False
        return revision, True

    def capture(self, req: ChangeRequest) -> ChangeReceipt:
        require(
            req.project_id == self.bound.project_id
            and req.workspace_id == self.bound.workspace_id
        )
        try:
            return self._capture(req)
        except CairnError as error:
            if error.code != "MEMORY_NOT_READY":
                raise
            # A dependency outage cannot undo publication. Under just the file
            # lock we may recover an existing receipt, never admit a new write.
            with self.store.lock():
                rev = self.store.head()
                self.bound.workspace(rev, check_code=False)
                files = self.store.read(rev)
                if receipt_path(req.idempotency_key) not in files:
                    raise
                prior, intro = self._lookup(files, rev, req.idempotency_key)
                require(prior.payload_hash == digest(req), "IDEMPOTENCY_KEY_REUSED")
                return self._receipt(prior, intro, False)

    def _capture(self, req: ChangeRequest) -> ChangeReceipt:
        with self.db.locked() as conn:
            rev = self.store.head()
            self.bound.workspace(rev, check_code=False)
            files = self.store.read(rev)
            if receipt_path(req.idempotency_key) in files:
                prior, intro = self._lookup(files, rev, req.idempotency_key)
                require(prior.payload_hash == digest(req), "IDEMPOTENCY_KEY_REUSED")
                self.db.project(conn, rev, files)
                return self._receipt(prior, intro, True)
            require(
                all(r.change_id != req.change_id for r in receipts(files)),
                "IDEMPOTENCY_KEY_REUSED",
            )
            require(rev == req.expected_memory_revision, "REVISION_CONFLICT")
            state = self._snapshot(rev, files)
            require(
                state.code.fingerprint == req.code_snapshot.fingerprint, "VERSION_UNRESOLVED"
            )
            changes, core = capture_files(self.bound, req, state.view, state.code, files)
            new, ready = self._publish(conn, state, changes)
            return self._receipt(core, new, ready)

    def proposal(self, proposal_id: str) -> Proposal:
        state = self.read()
        prop = state.view.proposals.get(checked_id(proposal_id))
        if not prop:
            raise CairnError("NOT_FOUND")
        return prop

    def review(
        self, proposal_id: str, proposal_digest: str, expected: str, *, approve: bool
    ) -> dict[str, object]:
        """Management entry only. Not registered with the MCP server."""
        with self.db.locked() as conn:
            rev = self.store.head()
            require(rev == expected, "REVISION_CONFLICT")
            files = self.store.read(rev)
            state = self._snapshot(rev, files)
            prop = state.view.proposals.get(checked_id(proposal_id))
            if not prop:
                raise CairnError("NOT_FOUND")
            require(
                prop.project_id == self.bound.project_id
                and prop.proposal_digest == proposal_digest
            )
            ancestor(self.store.path, prop.base_revision, rev)
            changes = reviewed_files(
                self.bound, prop, state.view, files, state.code, approve, rev
            )
            new, ready = self._publish(conn, state, changes)
            return {
                "memory_revision": new,
                "projection_status": "READY" if ready else "PENDING",
                "memory_id": prop.record.memory_id,
                "decision": "approved" if approve else "rejected",
            }

    def rebase(self, expected: str, code_commit: str) -> dict[str, object]:
        """Explicitly move the baseline only when the overlay remains compatible."""
        with self.db.locked() as conn:
            rev = self.store.head()
            require(rev == expected, "REVISION_CONFLICT")
            state = self._snapshot(rev, self.store.read(rev))
            require(state.code.head_commit == code_commit, "VERSION_UNRESOLVED")
            old = channel_records(self.store.read(state.view.base.base_memory_revision), MAIN)
            main = channel_records(state.files, MAIN)
            for mid in channel_records(state.files, self.bound.prefix):
                require(old.get(mid) == main.get(mid), "REBASE_REQUIRED")
            for anchor in {r.code_commit for r in main.values()}:
                ancestor(self.bound.repo, anchor, code_commit)
            base = state.view.base.model_copy(
                update={"base_code_commit": code_commit, "base_memory_revision": rev}
            )
            new, ready = self._publish(
                conn, state, {binding_name(self.bound.workspace_id): canonical(base)}
            )
            return {
                "memory_revision": new,
                "projection_status": "READY" if ready else "PENDING",
            }
