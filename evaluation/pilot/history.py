"""Replay only ancestors of the current task in a disposable code repository."""

from time import monotonic
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid4, uuid5

from cairn.archives import Archives
from cairn.binding import bind
from cairn.changes import ChangeRequest
from cairn.code import snapshot, source_digest
from cairn.context import MemoryQuery, QueryService
from cairn.evidence import markdown
from cairn.git import ancestor, check_oid, git
from cairn.safety import digest
from cairn.service import MemoryService
from cairn.views import fingerprint
from cairn.wiki import Wiki

from .collect import allowed, payload
from .workload import SPANS


def fixture_uuid(span):
    """Bind only the new memory ID to a pre-task source locator, independent of scoring."""
    return uuid5(NAMESPACE_URL, digest(["cairn-pilot-1", span.before, span.path, span.lines]))


def advance(upstream, repo, target, previous):
    target = check_oid(target)
    if previous:
        ancestor(upstream, previous, target)
    revisions = target + "\n" + ("^" + previous + "\n" if previous else "")
    pack = git(
        upstream, "pack-objects", "--stdout", "--revs", "--quiet", data=revisions.encode()
    )
    git(repo, "index-pack", "--stdin", data=pack)
    git(repo, "checkout", "--detach", "-q", target)
    code = snapshot(repo)
    assert code.head_commit == target and not code.dirty


class History:
    def __init__(self, base, upstream):
        self.upstream = upstream
        self.base = base
        self.repo = base / "code"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        self.previous = None
        self.service = None
        self.ids = {}
        self.records = {}
        self.times = {
            "capture": 0.0,
            "review": 0.0,
            "wiki": 0.0,
            "snapshot": 0.0,
            "archive": 0.0,
        }
        self.reviews = 0
        self.introduced = 0
        self.move_checks = {}

    def capture(self, span):
        start = monotonic()
        state = self.service.read()
        title, body, source = span.extract(self.repo)
        assert span.before == state.code.head_commit
        relations = []
        if span.relates:
            relations.append(
                dict(type="applies_to", target_id=self.ids[span.relates], source_ids=["src"])
            )
        draft = dict(
            kind=span.kind,
            title=title,
            body=body,
            scope=dict(modules=span.modules),
            sources=[source],
            relations=relations,
        )
        op = dict(op="create", record=draft)
        if span.replaces:
            previous = state.view.records[self.ids[span.replaces]]
            op.update(
                op="propose_supersession",
                target_id=previous.memory_id,
                expected_record_version=previous.record_version,
            )
        req = ChangeRequest.model_validate(
            dict(
                project_id="atlasrag",
                workspace_id="pilot",
                change_id=span.key,
                idempotency_key=span.key,
                summary="Record a pre-change source slice",
                code_snapshot=state.code,
                expected_memory_revision=state.revision,
                operations=[op],
            )
        )
        # The first UUID of create/propose_supersession is the new ID. Keep
        # the ordinary random generator for receipts, proposals and traces.
        fixed = fixture_uuid(span)
        first = iter([fixed])
        with patch("cairn.mutations.uuid4", side_effect=lambda: next(first, uuid4())):
            result = self.service.capture(req)
        assert result.durability == "COMMITTED" and result.projection_status == "READY"
        self.times["capture"] += monotonic() - start
        self.introduced += 1
        if result.proposal_ids:
            start = monotonic()
            proposal = self.service.proposal(result.proposal_ids[0])
            mid = proposal.record.memory_id
            if not span.pending:
                review = self.service.review(
                    proposal.proposal_id,
                    proposal.proposal_digest,
                    result.memory_revision,
                    approve=True,
                )
                assert review["memory_id"] == mid and review["projection_status"] == "READY"
                self.reviews += 1
            self.times["review"] += monotonic() - start
        else:
            (mid,) = result.accepted_ids
        assert mid == "mem-" + fixed.hex
        self.ids[span.key] = mid
        record = proposal.record if span.pending else self.service.read().view.records[mid]
        assert markdown(record) == payload(span, self.repo)
        self.records[span.key] = record

    def prepare(self, task):
        start = monotonic()
        advance(self.upstream, self.repo, task["before"], self.previous)
        self.previous = task["before"]
        if not self.service:
            self.service = MemoryService(
                bind(self.base / "cfg", self.base / "data", self.repo, "atlasrag", "pilot")
            )
            self.service.db.migrate()
        self.times["snapshot"] += monotonic() - start
        for span in SPANS:
            if span.start == task["task"]:
                self.capture(span)
        state = self.service.read()
        assert state.code.head_commit == task["before"] and not state.code.dirty
        active = state.view.applicable(state.code)
        expected = {
            s.key
            for s in SPANS
            if s.start <= task["task"]
            and not s.pending
            and (s.kind != "IMPLEMENTATION_FACT" or s.start == task["task"])
        }
        expected.difference_update(s.replaces for s in SPANS if s.start <= task["task"])
        assert set(active) == {self.ids[k] for k in expected}
        assert all(active[self.ids[k]] == self.records[k] for k in expected)
        # Hash pinned references and their contemporary files separately. A
        # changed document need not mean the quoted policy was withdrawn.
        sources = {key: r.sources[0] for key, r in self.records.items()}
        current = {source.path: None for source in sources.values()}
        for path in current:
            current[path] = source_digest(self.repo, task["before"], path)
        self.unchanged = {k for k, s in sources.items() if current[s.path] == s.content_sha256}
        # Separate diagnostic, not part of the scored tasks. The next
        # maintenance request is about the launcher, not cancellation.
        if 18 <= task["task"] <= 20:
            current = QueryService(self.service).query(
                MemoryQuery(
                    scope=dict(modules=["query", "stream"]), kinds=("IMPLEMENTATION_FACT",)
                )
            )
            paths = [r["sources"][0]["path"] for r in current["items"]]
            expect = {
                18: ["src/atlasrag/server/service.py"],
                19: ["src/atlasrag/server/cancellation.py"],
                20: [],
            }
            assert current["complete"] and paths == expect[task["task"]]
            self.move_checks[str(task["task"])] = paths
        scoped = QueryService(self.service).query(
            MemoryQuery(scope=dict(modules=task["modules"]), limit=50)
        )
        assert scoped["complete"] and {v["memory_id"] for v in scoped["items"]} == {
            self.ids[k] for k in allowed(task, True)
        }
        self.view = fingerprint(active)
        self.revision = state.revision
        start = monotonic()
        wiki = Wiki(self.service).build()
        assert wiki["memory_revision"] == state.revision and wiki["records"] == len(active)
        self.times["wiki"] += monotonic() - start

    def verify_archive(self):
        start = monotonic()
        archive = Archives(self.service)
        job = archive.create("pilot-end")
        assert job["state"] == "PUBLISHED" and job["verified"]
        checked = archive.verify(job["archive_id"])
        target = self.base / "restored"
        result = archive.restore(job["archive_id"], target)
        assert result["status"] == "RESTORED"
        recovered = MemoryService(
            bind(self.base / "new-cfg", target, self.repo, "atlasrag", "pilot")
        )
        before = self.service.read()
        after = recovered.read()
        assert before.files == after.files and before.revision == after.revision
        assert before.view == after.view and checked["receipts"] == self.introduced
        chosen = MemoryQuery(mandatory_only=True, limit=50)
        rules = QueryService(self.service).query(chosen)
        assert rules["complete"] and rules == QueryService(recovered).query(chosen)
        self.times["archive"] += monotonic() - start
        return dict(
            current_rules=rules["total_count"],
            same_set=True,
            receipts=checked["receipts"],
            relations=checked["relations"],
            rule_set_digest=digest(sorted(r["record_version"] for r in rules["items"])),
            review_operations=self.reviews,
            move_checks=self.move_checks,
            seconds=self.times,
        )
