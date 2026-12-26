"""Narrow writer for the frozen collector's batches of new, exact-snapshot facts."""

from uuid import uuid4

from ..changes import ChangeReceipt, ChangeRequest, ReceiptCore, receipt_path
from ..code import source_digests
from ..dsh_history import HISTORY_TAG
from ..errors import require
from ..models import CodeSnapshot, now
from ..mutations import _record
from ..safety import canonical, digest, scan
from ..service import MemoryService
from ..views import Files, View, receipts, record_path, validate_relations


class _HistoryWriter(MemoryService):
    """No public capture endpoint. The only caller is dsh_history.publish.

    Keep MemoryService.capture's binding and outage checks, the ordinary locks and
    publication, but validate all sources in a batch against one immutable tree.
    """

    def _facts(
        self, req: ChangeRequest, view: View, code: CodeSnapshot
    ) -> tuple[Files, ReceiptCore]:
        scan(canonical(req))
        require(not view.stale_main, "REBASE_REQUIRED")
        require(
            not code.dirty and code.fingerprint == req.code_snapshot.fingerprint,
            "VERSION_UNRESOLVED",
        )
        require(
            req.change_id == req.idempotency_key
            and req.change_id.startswith("history-")
            and not (
                req.changed_paths
                or req.test_evidence
                or req.wiki_changes
                or req.lesson_reviews
                or req.noop_reason
            )
            and 1 <= len(req.operations) <= 32
        )
        expected = {}
        for op in req.operations:
            draft = op.record
            require(
                draft is not None
                and op.op == "create"
                and op.target_id is None
                and op.publish_to == "workspace"
                and draft.kind == "IMPLEMENTATION_FACT"
                and draft.scope.concepts == (HISTORY_TAG,)
                and not draft.scope.modules
                and not (
                    draft.relations or draft.diagnosis or draft.conditions or draft.exceptions
                )
                and len(draft.sources) == 1
            )
            assert draft is not None
            src = draft.sources[0]
            require(
                src.kind == "code"
                and src.source_id == "file"
                and src.symbol is None
                and src.repo == self.bound.project_id
                and src.code_commit == code.head_commit
                and draft.title == src.path
                and draft.scope.paths == (src.path,)
                and src.path not in expected,
                "SOURCE_UNVERIFIED",
            )
            expected[src.path] = src.content_sha256
        require(
            source_digests(self.bound.repo, code.head_commit, set(expected)) == expected,
            "SOURCE_UNVERIFIED",
        )
        require(
            req.change_id
            == "history-"
            + digest(
                [
                    self.bound.workspace_id,
                    code.fingerprint,
                    req.expected_memory_revision,
                    [digest(op.record) for op in req.operations],
                ]
            ),
            "IDEMPOTENCY_KEY_REUSED",
        )
        out: Files = {}
        ids = []
        for op in req.operations:
            record = _record(self.bound, op, None, req, code)
            require(
                record.lifecycle == "accepted"
                and record.applicability.snapshot == code.fingerprint
            )
            validate_relations({**view.records, record.memory_id: record}, pending=True)
            ids.append(record.memory_id)
            out[record_path(self.bound.prefix, record.memory_id)] = record.markdown()
        receipt = ReceiptCore(
            receipt_id="rcpt-" + uuid4().hex,
            project_id=self.bound.project_id,
            workspace_id=self.bound.workspace_id,
            change_id=req.change_id,
            key_digest=digest(req.idempotency_key),
            payload_hash=digest(req),
            code_snapshot=code,
            summary=req.summary,
            changed_paths=(),
            test_evidence=(),
            noop_reason=None,
            knowledge_effect="UPDATED",
            accepted_ids=tuple(ids),
            proposal_ids=(),
            trace_id=uuid4().hex,
            created_at=now(),
            author=self.bound.actor,
        )
        out[receipt_path(req.idempotency_key)] = canonical(receipt)
        return out, receipt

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
            changes, core = self._facts(req, state.view, state.code)
            new, ready = self._publish(conn, state, changes)
            return self._receipt(core, new, ready)
