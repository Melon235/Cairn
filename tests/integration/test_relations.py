import asyncio
import json
import subprocess
import sys

import pytest
from mcp import Client

from cairn.context import ContextRequest, GetRequest, MemoryQuery, QueryService
from cairn.errors import CairnError
from cairn.relations import NODE_LIMIT
from cairn.safety import canonical, sha
from cairn.wiki import Wiki

from .support import approve, create, draft, modify, request
from .test_mcp import invoke, server


def edge(target, kind="applies_to"):
    return dict(target_id=target, type=kind, source_ids=["src"])


def related(anchor, kind="applies_to", direction="incoming", **kwargs):
    return MemoryQuery(
        relation=dict(anchor_id=anchor, edge=kind, direction=direction), **kwargs
    )


def context(**kwargs):
    return ContextRequest(task="retry", phase="plan", token_budget=100000, **kwargs)


def fact(service, key, target, **extra):
    return service.capture(
        create(service, key, kind="IMPLEMENTATION_FACT", relations=[edge(target)], **extra)
    ).accepted_ids[0]


def test_full_pages_one_hop_budget_and_registered_edge_integrity(service, monkeypatch, repo):
    monkeypatch.setenv("CAIRN_RELATIONS", "1")
    rule = approve(service, service.capture(create(service)))
    ids = [fact(service, f"f-{i}", rule) for i in range(NODE_LIMIT + 2)]
    second = fact(service, "second", ids[0])
    q = QueryService(service)
    result = q.context(context())
    paths = result.related_implementations_and_tests
    assert len(paths) == NODE_LIMIT and len({p["memory_id"] for p in paths}) == NODE_LIMIT
    assert all(p["anchor_id"] == rule and p["memory_id"] != second for p in paths)
    assert not result.coverage.complete and result.coverage.relation_omitted == 2
    assert result.coverage.omitted == 2
    cursor = None
    pages = []
    while True:
        page = q.query(related(rule, limit=3, cursor=cursor))
        assert page["total_count"] == len(ids)
        pages.extend(row["memory_id"] for row in page["items"])
        cursor = page["next_cursor"]
        if not cursor:
            assert page["complete"]
            break
        assert not page["complete"]
        with pytest.raises(CairnError, match="CURSOR_EXPIRED"):
            q.query(related(ids[0], limit=3, cursor=cursor))
    assert pages == sorted(ids)
    back = q.query(related(ids[0], direction="outgoing"))
    assert [r["memory_id"] for r in back["items"]] == [rule]
    with service.db.connection() as conn:
        conn.execute(
            "DELETE FROM cairn_v1.edges WHERE store_id=%s AND source_id=%s",
            (service.db.store_id, ids[0]),
        )
    for read in [lambda: q.query(related(rule)), lambda: q.context(context())]:
        with pytest.raises(CairnError, match="MEMORY_NOT_READY"):
            read()
    service.repair()
    assert q.query(related(rule))["total_count"] == len(ids)
    (repo / "scratch").write_text("new code")
    assert q.query(related(rule))["total_count"] == 0
    assert not q.context(context()).related_implementations_and_tests


def test_lifecycle_query_follows_entire_chain_and_never_revives(service, monkeypatch):
    monkeypatch.setenv("CAIRN_RELATIONS", "1")
    first = approve(service, service.capture(create(service)))
    active = first
    q = QueryService(service)
    for n in range(3):
        current = service.read().view.records[active]
        p = service.capture(
            modify(service, current, f"v{n}", "propose_supersession", title=f"version {n}")
        )
        assert q.query(MemoryQuery())["items"][0]["memory_id"] == active
        active = approve(service, p)
    page = q.query(related(first, "supersedes"))
    assert page["relation_hops"] == 3 and page["items"][0]["memory_id"] == active
    assert page["total_count"] == 1
    with pytest.raises(CairnError, match="NOT_FOUND"):
        q.get(GetRequest(memory_id=first))
    assert q.context(context()).mandatory_constraints == page["items"]
    old = service.read().view.records[active]
    approve(service, service.capture(modify(service, old, "deprecate", "deprecate_proposal")))
    assert not q.query(related(first, "supersedes"))["items"]
    assert not q.context(context()).mandatory_constraints


def test_cross_scope_unpublished_and_inactive_edges_denied(service, monkeypatch):
    monkeypatch.setenv("CAIRN_RELATIONS", "1")
    bill = {"modules": ["billing"]}
    rule = approve(service, service.capture(create(service, scope=bill)))
    before = service.store.head()
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        fact(service, "other", rule, scope={"modules": ["stock"]})
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        service.capture(create(service, "main", publish_to="main", relations=[edge(rule)]))
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        fact(service, "missing", "unknown")
    assert before == service.store.head()
    fact(service, "bill", rule, scope=bill)
    q = QueryService(service)
    with pytest.raises(CairnError, match="NOT_FOUND"):
        q.query(related(rule, scope={"modules": ["stock"]}))
    assert not q.context(
        context(scope={"modules": ["stock"]})
    ).related_implementations_and_tests
    assert len(q.context(context(scope=bill)).related_implementations_and_tests) == 1


def test_verified_by_does_not_attest_test_success(service, repo, monkeypatch):
    monkeypatch.setenv("CAIRN_RELATIONS", "1")
    (repo / "test_retry.py").write_text("def test_retry(): pass\n")
    subprocess.run(["git", "-C", repo, "add", "test_retry.py"], check=True)
    subprocess.run(["git", "-C", repo, "commit", "-qm", "test retry"], check=True)
    target = service.capture(create(service, "v", kind="IMPLEMENTATION_FACT")).accepted_ids[0]
    sources = draft(service)["sources"]
    sources.append(
        {
            **sources[0],
            "source_id": "test-ref",
            "path": "test_retry.py",
            "kind": "test",
            "content_sha256": sha((repo / "test_retry.py").read_bytes()),
        }
    )
    link = {**edge(target, "verified_by"), "source_ids": ["test-ref"]}
    rule = approve(service, service.capture(create(service, relations=[link], sources=sources)))
    pack = QueryService(service).context(context())
    item = pack.related_implementations_and_tests[0]
    assert item["anchor_id"] == rule and item["relation"] == link
    assert item["validation_state"] == "source_checked"
    assert b"trusted_run_verified" not in canonical(pack)


def test_independent_flags_no_hidden_authority_or_partial_excerpts(service, monkeypatch):
    rule = approve(service, service.capture(create(service)))
    f = fact(service, "test", rule, body="A" * 10000)
    service.capture(create(service, "pending", title="never-effective"))
    wiki = Wiki(service)
    revision = service.store.head()
    built = wiki.build()
    assert built["sha256"] == wiki.build()["sha256"] and built["records"] == 2
    assert service.store.head() == revision
    assert "never-effective" not in wiki.path.read_text()
    for graph, nav in ((0, 0), (1, 0), (0, 1), (1, 1)):
        monkeypatch.setenv("CAIRN_RELATIONS", str(graph))
        monkeypatch.setenv("CAIRN_WIKI", str(nav))
        q = QueryService(service)
        result = q.context(context())
        assert bool(result.related_implementations_and_tests) == bool(graph)
        assert bool(result.navigation) == bool(nav)
        assert result.mandatory_constraints[0]["memory_id"] == rule
        assert result.budget.used == len(canonical(result)) and result.coverage.complete
        if not graph:
            with pytest.raises(CairnError, match="NOT_IMPLEMENTED"):
                q.query(related(rule))
        small = q.context(context().model_copy(update={"token_budget": 5000}))
        assert small.mandatory_constraints and not small.implementation_facts
        assert not small.related_implementations_and_tests
        assert all(row["memory_id"] != f for row in small.navigation)
        assert not small.coverage.complete and small.coverage.relation_omitted == graph


def test_cli_hierarchical_wiki_is_scoped_and_version_checked(
    service, monkeypatch, tmp_path, repo
):
    monkeypatch.setenv("CAIRN_WIKI", "1")
    hostile = "label\n```\n<img src=x>"
    scope = dict(modules=["orders", "billing", hostile])
    first = approve(service, service.capture(create(service, title=hostile, scope=scope)))
    other = approve(
        service,
        service.capture(
            create(service, "other", title="inventory", scope={"modules": ["stock"]})
        ),
    )
    q = QueryService(service)
    req = context(scope={"modules": ["billing"]})
    assert "WIKI_UNAVAILABLE" in q.context(req).degradation_reasons
    cmd = [
        sys.executable,
        "-m",
        "cairn.cli",
        "--config",
        str(tmp_path / "cfg"),
        "wiki",
        "build",
    ]
    built = json.loads(subprocess.check_output(cmd))
    wiki = Wiki(service)
    raw = wiki.path.read_text()
    assert built["records"] == 2 and built["path"] == str(wiki.path)
    assert raw.count("## Module ") == 4 and "\n<img" not in raw
    assert sha((repo / "design.md").read_bytes()) in raw
    full = q.context(req)
    (row,) = full.navigation
    assert (
        row["memory_id"] == first
        and row["record_version"] == full.mandatory_constraints[0]["record_version"]
    )
    assert row["source_ids"] == ["src"] and not row["authority"]
    assert other.encode() not in canonical(full)
    wiki.path.write_text(raw.replace("label", "faked"))
    damaged = q.context(req)
    assert "WIKI_STALE" in damaged.degradation_reasons and not damaged.navigation
    assert damaged.mandatory_constraints == full.mandatory_constraints and "faked" not in str(
        damaged
    )
    wiki.build()
    (repo / "new").write_text("change")
    assert "WIKI_STALE" in q.context(req).degradation_reasons
    wiki.build()
    service.capture(request(service, "noop", noop_reason="format"))
    assert not q.context(req).navigation
    wiki.path.unlink()
    wiki.path.symlink_to(repo / "design.md")
    assert "WIKI_UNAVAILABLE" in q.context(req).degradation_reasons
    with pytest.raises(CairnError):
        wiki.build()
    assert (repo / "design.md").read_text().startswith("Retry must retain")


def test_mcp_tools_use_server_flags_and_typed_queries(service, tmp_path):
    rule = approve(service, service.capture(create(service)))
    mid = fact(service, "implementation", rule)
    Wiki(service).build()
    params = server(tmp_path / "cfg")
    params.env.update(CAIRN_RELATIONS="1", CAIRN_WIKI="1")

    async def run():
        async with Client(params, read_timeout_seconds=15) as client:
            page = await invoke(client, "memory_query", related(rule).model_dump())
            assert page["items"][0]["memory_id"] == mid
            result = await invoke(client, "context_get", context().model_dump())
            assert result["related_implementations_and_tests"][0]["memory_id"] == mid
            assert len(result["navigation"]) == 2
            await invoke(client, "memory_query", {"statement": "arbitrary"}, "INVALID_REQUEST")

    asyncio.run(run())


@pytest.mark.parametrize("kind", ["LESSON", "BUSINESS_RULE", "IMPLEMENTATION_FACT"])
def test_edit_cannot_rebind_supersession_provenance(service, repo, kind):
    def accept(result):
        if result.accepted_ids:
            return result.accepted_ids[0]
        return approve(service, result)

    (repo / "other.md").write_text("Separate unrelated test reference.\n")
    subprocess.run(["git", "-C", repo, "add", "other.md"], check=True)
    subprocess.run(["git", "-C", repo, "commit", "-qm", "extra reference"], check=True)
    base = dict(conditions=["On retry"])
    mid = accept(service.capture(create(service, kind=kind, **base)))
    before = service.read().view.records[mid]
    replaced = accept(
        service.capture(modify(service, before, "new", "propose_supersession", **base))
    )
    current = service.read().view.records[replaced]
    original = current.sources[0].model_dump()
    wrong = {
        **original,
        "path": "other.md",
        "content_sha256": sha((repo / "other.md").read_bytes()),
    }
    revision = service.store.head()
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        service.capture(modify(service, current, "swap", sources=[wrong], **base))
    assert service.store.head() == revision
    if kind != "IMPLEMENTATION_FACT":
        subprocess.run(
            ["git", "-C", repo, "commit", "-qm", "later", "--allow-empty"], check=True
        )
        with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
            service.capture(modify(service, current, "changed-commit", **base))
    new = {**draft(service)["sources"][0], "source_id": "extra"}
    assert (
        accept(
            service.capture(
                modify(
                    service,
                    current,
                    "revise",
                    title="Reworded",
                    sources=[original, new],
                    **base,
                )
            )
        )
        == replaced
    )
    edited = service.read().view.records[replaced]
    assert edited.sources[0] == current.sources[0] and edited.relations == current.relations


def test_older_pending_edit_must_recheck_approval_source(service, repo):
    from cairn.mutations import reviewed_files

    rule = approve(service, service.capture(create(service)))
    old = service.read().view.records[rule]
    mid = approve(service, service.capture(modify(service, old, "v2", "propose_supersession")))
    current = service.read().view.records[mid]
    receipt = service.capture(modify(service, current, "edit"))
    proposal = service.proposal(receipt.proposal_ids[0])
    state = service.read()
    # Simulate a pending draft from before the check, pointing at the same file
    # bytes under a different semantic source kind.
    rebound = current.sources[0].model_copy(update={"kind": "decision"})
    changed = proposal.record.model_copy(update={"sources": (rebound,)})
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        reviewed_files(
            service.bound,
            proposal.model_copy(update={"record": changed}),
            state.view,
            state.files,
            state.code,
            True,
            state.revision,
        )


def test_wiki_size_scales_linearly_and_has_a_hard_limit(service, monkeypatch):
    monkeypatch.setenv("CAIRN_WIKI", "1")
    modules = [f"mod{i:03}" for i in range(128)]
    mid = approve(service, service.capture(create(service, scope={"modules": modules})))
    wiki = Wiki(service)
    state = service.read()
    large, entries = wiki.render(state)
    record = state.view.records[mid]
    assert large.count(record.record_version.encode()) == 1 and len(entries) == 1
    assert large.count(b'"content_sha256"') == 1
    assert wiki.build()["sha256"] == sha(large)
    # Halve the local module membership, keeping all other fields identical.
    state.view.records[mid] = record.model_copy(
        update={"scope": record.scope.model_copy(update={"modules": tuple(modules[:64])})}
    )
    small, _ = wiki.render(state)
    assert len(large) < 2.1 * len(small)
    monkeypatch.setattr("cairn.wiki.MAX_WIKI_BYTES", 1024)
    with pytest.raises(CairnError, match="WIKI_UNAVAILABLE"):
        wiki.build()
    assert wiki.path.read_bytes() == large
    pack = QueryService(service).context(context(scope={"modules": [modules[0]]}))
    assert "WIKI_UNAVAILABLE" in pack.degradation_reasons
    assert not pack.navigation and pack.mandatory_constraints[0]["memory_id"] == mid
