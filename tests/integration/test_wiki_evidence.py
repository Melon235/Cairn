"""Real PG publications. The deterministic wire double exercises the trust boundary."""

from pathlib import Path

import pytest
from psycopg.types.json import Jsonb

from cairn import atlas
from cairn.context import ContextRequest, MemoryQuery, QueryService, TaskScope
from cairn.errors import CairnError
from cairn.evidence import Entry, WikiEntry, maintenance, publication, sync
from cairn.git import git
from cairn.pages import WikiGet
from cairn.safety import canonical, digest, sha
from cairn.service import MemoryService

from .support import approve, create, draft, modify, request
from .test_index import Adapter
from .test_pages import accepted_rule, op_ref, page, proposal_ref, record_ref
from .test_relations import edge

GET = WikiGet(page_id="retry")
QUERY = ContextRequest(
    task="Retry batch ID after a timeout",
    phase="implement",
    scope=TaskScope(modules=("ingestion",)),
    token_budget=48000,
)


class Sections(Adapter):
    def __init__(self):
        super().__init__()
        self.raw = {}
        self.only_wiki = False
        self.rerank_score = 0.8

    def invoke(self, data, *, gateway=None):
        if data["action"] == "build":
            out = super().invoke(data)
            for name, doc in out["documents"].items():
                if name in data["reuse"]:
                    continue
                raw = (Path(data["directory"]) / name).read_bytes()
                self.raw[name] = raw
                parent = "parent_" + name[:32]
                doc.update(
                    parents={parent: sha(raw)},
                    hits={"hit": dict(context_id=parent, sha256=sha(raw))},
                )
            return out
        self.history.append(data)
        parents = []
        for name, doc in data["documents"].items():
            if self.only_wiki and not self.raw[name].startswith(b"# Retry protocol"):
                continue
            parents.append(
                dict(
                    document_id=doc["document_id"],
                    revision_id=doc["revision_id"],
                    retrieval_chunk_ids=["hit"],
                    context_id=doc["hits"]["hit"]["context_id"],
                    content=self.raw[name].decode(),
                    scores={"rerank_score": self.rerank_score},
                )
            )
        return dict(
            mode="HYBRID",
            ordering="RERANKER",
            dense_hits=len(parents),
            bm25_hits=len(parents),
            evidence=parents[:5],
        )


@pytest.fixture
def wire(monkeypatch):
    monkeypatch.setenv("CAIRN_RELATIONS", "1")
    adapter = Sections()
    monkeypatch.setattr(atlas, "configured", lambda: True)
    monkeypatch.setattr(atlas, "backend", lambda: "e" * 64)
    monkeypatch.setattr(atlas, "invoke", adapter.invoke)
    return adapter


def publish(service):
    rule = accepted_rule(service)
    impl = draft(
        service,
        kind="IMPLEMENTATION_FACT",
        title="Import retry",
        body="A retried attempt carries the original batch ID.",
        relations=[edge(rule.memory_id)],
        scope={"modules": ["ingestion"]},
    )
    receipt = service.capture(
        request(
            service,
            "guide",
            operations=[dict(op="create", record=impl)],
            wiki_changes=[page(record_ref(rule), op_ref())],
        )
    )
    return rule, receipt


def test_mixed_generation_registered_one_hop_and_exact_byte_accounting(service, wire):
    rule, receipt = publish(service)
    assert receipt.wiki_results[0].index_status == "NOT_INDEXED"
    assert service.wiki_get(GET)["index_status"] == "NOT_INDEXED"
    indexed = sync(service)
    assert indexed["documents"] == 4
    sections = [raw for raw in wire.raw.values() if raw.startswith(b"# Retry protocol")]
    assert len(sections) == 2 and all(b"\n## " not in data for data in sections)
    with service.db.connection() as conn:
        p = publication(service.db, conn)
        entries = list(p.entries.values())
        assert sum(isinstance(e, Entry) for e in entries) == 2
        assert {e.section_id for e in entries if isinstance(e, WikiEntry)} == {
            "identity",
            "attempt",
        }
    assert service.wiki_get(GET)["index_status"] == "READY"
    assert service.change_get("guide").wiki_results == receipt.wiki_results
    assert service.change_get("guide").index_status == "READY"
    pack = QueryService(service).context(QUERY)
    assert pack.coverage.complete and pack.budget.used == len(canonical(pack))
    docs = wire.history[-1]["documents"]
    assert len({d["source_group"] for d in docs.values()}) == 3
    assert len({d["source_group"] for n, d in docs.items() if wire.raw[n] in sections}) == 1
    assert all("source_group" not in d for d in pack.supporting_documents)
    assert len(pack.related_implementations_and_tests) == 1
    assert {d["document_kind"] for d in pack.supporting_documents} == {"memory", "wiki"}
    assert {d["body"] for d in pack.wiki_context} == {s["body"] for s in page()["sections"]}
    assert all(not s["authority"] for s in pack.wiki_context)
    assert pack.mandatory_constraints[0]["memory_id"] == rule.memory_id
    assert {ref["memory_id"] for ref in pack.wiki_context[0]["references"]} == {
        rule.memory_id,
        receipt.accepted_ids[0],
    }
    assert len({d["context_id"] for d in pack.supporting_documents}) == 4
    for doc in pack.supporting_documents:
        if doc["document_kind"] == "wiki":
            assert doc["page_version"] == receipt.wiki_results[0].page_version
            assert "memory_id" not in doc and doc["references"]
        else:
            assert "page_id" not in doc and doc["sources"]
    wire.only_wiki = True
    only = QueryService(service).context(QUERY)
    assert len(only.wiki_context) == 2 and len(only.mandatory_constraints) == 1
    assert only.implementation_facts[0]["memory_id"] == receipt.accepted_ids[0]
    assert len(only.related_implementations_and_tests) == 1
    with maintenance(service.db):
        assert service.wiki_get(GET)["index_status"] == "NOT_INDEXED"
        fallback = QueryService(service).context(QUERY)
        assert not fallback.wiki_context and fallback.mandatory_constraints
        assert fallback.degradation_reasons == ["ATLASRAG_MAINTENANCE"]


def test_pending_newer_draft_noop_and_failed_update_never_revive_old_sections(service, wire):
    rule, receipt = publish(service)
    version = receipt.wiki_results[0].page_version
    first = sync(service)
    service.capture(request(service, "noop", noop_reason="No business changes"))
    same = service.wiki_get(GET)
    assert same["index_status"] == "READY" and same["page"]["page_version"] == version
    prior = QueryService(service).context(QUERY)
    assert prior.degradation_reasons == ["INDEX_LAG"] and len(prior.wiki_context) == 2
    proposal = service.capture(create(service, "proposed", body="unapproved rule"))
    pending = service.capture(
        request(
            service,
            "draft",
            wiki_changes=[
                page(
                    proposal_ref(proposal.proposal_ids[0]), version=version, body="pending page"
                )
            ],
        )
    )
    assert (
        service.wiki_get(GET.model_copy(update={"view": "latest"}))["index_status"]
        == "NOT_INDEXED"
    )
    draft_result = QueryService(service).context(QUERY)
    assert (
        len(draft_result.wiki_context) == 2
        and "pending page" not in draft_result.model_dump_json()
    )
    assert sync(service)["documents"] == 4
    assert not any(
        b"pending page" in raw or b"unapproved rule" in raw for raw in wire.raw.values()
    )
    service.capture(
        request(
            service,
            "edit",
            wiki_changes=[
                page(
                    record_ref(rule),
                    version=pending.wiki_results[0].page_version,
                    body="Updated identity",
                )
            ],
        )
    )
    assert service.wiki_get(GET)["index_status"] == "NOT_INDEXED"

    def fail(point):
        if point == "before_index_publish":
            raise RuntimeError

    with pytest.raises(RuntimeError):
        sync(MemoryService(service.bound, fault=fail))
    lag = QueryService(service).context(QUERY)
    assert not lag.wiki_context and lag.degradation_reasons == ["INDEX_LAG"]
    assert len(lag.supporting_documents) == 2 and len(wire.history[-1]["documents"]) == 2
    assert all(d["document_kind"] == "memory" for d in lag.supporting_documents)
    assert sync(service)["generation"] != first["generation"]
    updated = QueryService(service).context(QUERY)
    assert "Updated identity" in updated.model_dump_json() and updated.coverage.complete


def test_page_and_every_record_reference_need_scope_and_full_conditions(service, wire):
    rule = accepted_rule(service)
    big = draft(
        service,
        kind="LESSON",
        scope={"modules": ["billing"]},
        conditions=["x" * 8000],
        exceptions=["Exclude expired tickets"],
    )
    service.capture(
        request(
            service,
            "scoped",
            operations=[dict(op="create", record=big)],
            wiki_changes=[page(record_ref(rule), op_ref())],
        )
    )
    sync(service)
    q = QueryService(service)
    for modules, expected in [(("ingestion",), 1), (("billing",), 2), (("other",), 1)]:
        pack = q.context(QUERY.model_copy(update={"scope": TaskScope(modules=modules)}))
        assert not pack.wiki_context
        assert len(wire.history[-1]["documents"]) == expected
    scope = TaskScope(modules=("billing", "ingestion"))
    small = q.context(QUERY.model_copy(update={"scope": scope, "token_budget": 6500}))
    assert small.mandatory_constraints and not small.lessons and not small.wiki_context
    assert small.coverage.wiki_omitted == 2 and not small.coverage.complete
    assert all(d["document_kind"] == "memory" for d in small.supporting_documents)
    assert small.budget.used == len(canonical(small))
    overflow = q.context(QUERY.model_copy(update={"scope": scope, "token_budget": 100}))
    assert overflow.error_code == "MANDATORY_CONTEXT_OVERFLOW"
    assert not overflow.wiki_context and not overflow.supporting_documents
    assert (
        q.query(MemoryQuery.model_validate(overflow.coverage.mandatory_query))["items"][0][
            "memory_id"
        ]
        == rule.memory_id
    )
    full = q.context(QUERY.model_copy(update={"scope": scope}))
    assert full.wiki_context and full.lessons[0]["exceptions"] == ["Exclude expired tickets"]


def test_changed_committed_source_suppresses_old_hits_and_links_but_keeps_rule(
    service, wire, repo
):
    rule, _ = publish(service)
    sync(service)
    (repo / "design.md").write_text("Different instructions for retry.\n")
    git(repo, "commit", "-qam", "Source changed")
    pack = QueryService(service).context(QUERY)
    assert pack.degradation_reasons == ["INDEX_LAG"]
    assert pack.mandatory_constraints[0]["memory_id"] == rule.memory_id
    assert {r["reason"] for r in pack.stale_references} == {
        "SOURCE_MOVED_OR_CHANGED",
        "WIKI_REVIEW_REQUIRED",
    }
    assert not pack.related_implementations_and_tests and not pack.wiki_context
    assert not pack.supporting_documents and len(wire.history) == 1
    assert sync(service)["documents"] == 0
    with pytest.raises(CairnError, match="WIKI_STALE"):
        service.wiki_get(GET)


def test_supersession_cannot_reactivate_a_previous_section(service, wire):
    old, _ = publish(service)
    sync(service)
    replacement = approve(
        service,
        service.capture(
            modify(
                service, old, "new-rule", "propose_supersession", body="Use the new retry key."
            )
        ),
    )
    pack = QueryService(service).context(QUERY)
    assert [r["memory_id"] for r in pack.mandatory_constraints] == [replacement]
    assert not pack.wiki_context and not pack.related_implementations_and_tests
    assert pack.degradation_reasons == ["INDEX_LAG"]
    assert not any(old.memory_id == d.get("memory_id") for d in pack.supporting_documents)
    assert any(w["reason"] == "WIKI_REVIEW_REQUIRED" for w in pack.stale_references)


def test_tampered_page_projection_or_renamed_section_cannot_feed_search(service, wire):
    publish(service)
    sync(service)
    with service.db.connection() as conn:
        p = publication(service.db, conn)
        mapping = p.model_dump(mode="json")
        entry = next(e for e in mapping["entries"].values() if e.get("document_kind") == "wiki")
        entry["section_id"] = "other"
        conn.execute(
            "UPDATE cairn_v1.evidence SET mapping=%s,mapping_hash=%s WHERE store_id=%s",
            (Jsonb(mapping), digest(mapping), service.db.store_id),
        )
    pack = QueryService(service).context(QUERY)
    assert pack.degradation_reasons == ["INDEX_UNAVAILABLE"] and not pack.wiki_context
    assert pack.mandatory_constraints and len(wire.history) == 1
    with service.db.connection() as conn:
        conn.execute(
            "DELETE FROM cairn_v1.wiki_pages WHERE store_id=%s", (service.db.store_id,)
        )
    with pytest.raises(CairnError, match="MEMORY_NOT_READY"):
        QueryService(service).context(QUERY)
    assert len(wire.history) == 1


def test_unselected_source_change_preserves_read_but_blocks_joint_ranking(service, wire, repo):
    from cairn.code import source_digest
    from cairn.git import commit

    (repo / "extra.md").write_text("Second source.\n")
    git(repo, "add", "extra.md")
    git(repo, "commit", "-qm", "Add another source")
    src = draft(service)["sources"][0]
    extra = dict(
        src,
        source_id="extra",
        path="extra.md",
        content_sha256=source_digest(repo, commit(repo), "extra.md"),
    )
    rule = approve(
        service, service.capture(create(service, "two-sources", sources=[src, extra]))
    )
    service.capture(
        request(
            service,
            "one-source",
            wiki_changes=[page(record_ref(service.read().view.records[rule]))],
        )
    )
    sync(service)
    assert service.wiki_get(GET)["index_status"] == "READY"
    (repo / "extra.md").write_text("Changed.\n")
    git(repo, "commit", "-qam", "Change unselected source")
    page_read = service.wiki_get(GET)
    assert page_read["current"] and page_read["index_status"] == "NOT_INDEXED"
    ctx = QueryService(service).context(QUERY)
    assert ctx.degradation_reasons == ["INDEX_LAG"]
    assert ctx.mandatory_constraints and not ctx.wiki_context and not ctx.supporting_documents
    assert len(wire.history) == 1


def test_dsh_local_atlas_never_constructs_external_gateway(service, wire, monkeypatch):
    from cairn.dsh_recall import Recall, recall
    from cairn.rerank import Gateway

    publish(service)
    sync(service)
    monkeypatch.setenv("CAIRN_RERANK_ENV", "/synthetic/do-not-open")

    def forbidden(*args, **kwargs):
        pytest.fail("dsh local recall must never access an external rerank policy")

    monkeypatch.setattr(Gateway, "for_request", forbidden)
    result = recall(
        service,
        Recall(task=QUERY.task, scope=QUERY.scope),
        service.bound.repo,
        atlas_local=True,
    )
    assert result["ranking"] == "ATLAS_BGE+LOCAL_BM25"
    assert result["indexed"] == result["revision"]
    assert result["wiki"] and not result["degraded"]


def test_dsh_does_not_fill_weak_semantic_only_hits(service, wire):
    from cairn.dsh_recall import Recall, recall

    source = draft(
        service, kind="IMPLEMENTATION_FACT", title="Batch", body="Frozen idempotence"
    )
    service.capture(
        request(
            service,
            "precision",
            operations=[dict(op="create", record=source)],
            wiki_changes=[page(op_ref(), body="Sticky retries")],
        )
    )
    sync(service)
    scoped = Recall(task="unrelated", scope=QUERY.scope)
    for value in (0.0001, 0.5):
        wire.rerank_score = value
        limited = recall(service, scoped, service.bound.repo, atlas_local=True)
        assert limited["ranking"] == "ATLAS_BGE+LOCAL_BM25"
        assert not limited["evidence"] and not limited["wiki"]
    direct = recall(
        service,
        Recall(task="idempotence", scope=QUERY.scope),
        service.bound.repo,
        atlas_local=True,
    )
    assert direct["evidence"] and not direct["wiki"]
    wire.rerank_score = 0.82
    strong = recall(service, scoped, service.bound.repo, atlas_local=True)
    assert len(strong["evidence"]) == len(strong["wiki"]) == 1
    assert strong["evidence"][0]["intents"] == []
