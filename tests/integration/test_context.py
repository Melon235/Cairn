import pytest

from cairn.context import ContextRequest, MemoryQuery, QueryService
from cairn.errors import CairnError

from .support import approve, create, request


def test_no_candidate_as_rule_and_full_budget_page(service):
    queries = QueryService(service)
    p = service.capture(
        create(service, body="Never replace the batch ID.", exceptions=["new batches"])
    )
    pack = queries.context(ContextRequest(task="retry", phase="plan", include_proposals=True))
    assert len(pack.proposals) == 1 and not pack.mandatory_constraints
    mid = approve(service, p)
    pack = queries.context(ContextRequest(task="retry", phase="review", token_budget=100))
    assert pack.error_code == "MANDATORY_CONTEXT_OVERFLOW" and not pack.coverage.complete
    assert not pack.mandatory_constraints and pack.coverage.mandatory_omitted == 1
    page = queries.query(MemoryQuery.model_validate(pack.coverage.mandatory_query))
    assert page["items"][0]["exceptions"] == ["new batches"]
    assert page["items"][0]["memory_id"] == mid
    assert page["total_count"] == 1


def test_cursor_is_bound_to_filter_code_and_revision(service):
    queries = QueryService(service)
    for i in range(3):
        service.capture(create(service, f"c{i}", kind="IMPLEMENTATION_FACT", title=f"f{i}"))
    first = queries.query(MemoryQuery(limit=1))
    cursor = first["next_cursor"]
    assert first["total_count"] == 3 and cursor
    second = queries.query(MemoryQuery(limit=1, cursor=cursor))
    assert second["items"][0] != first["items"][0]
    for args in (dict(kinds=["LESSON"], cursor=cursor), dict(cursor=cursor + "x")):
        with pytest.raises(CairnError, match="CURSOR_EXPIRED"):
            queries.query(MemoryQuery(limit=1, **args))
    service.capture(request(service, "c4", noop_reason="Format only"))
    with pytest.raises(CairnError, match="CURSOR_EXPIRED"):
        queries.query(MemoryQuery(limit=1, cursor=cursor))


def test_rule_scope_stale_source_and_task_snapshot(service, repo):
    import subprocess

    from cairn.safety import canonical

    response = service.capture(create(service, scope={"paths": ["api/**/retry.py"]}))
    rule = approve(service, response)
    ctx = QueryService(service)
    query = {"task": "new feature", "phase": "plan"}
    ambiguous = ctx.context(ContextRequest(**query))
    assert ambiguous.applicability_status == "SCOPE_UNRESOLVED"
    assert not ambiguous.coverage.complete and not ambiguous.mandatory_constraints
    assert ctx.query(MemoryQuery(mandatory_only=True))["total_count"] == 1
    other = ctx.context(ContextRequest(**query, scope={"paths": ["api/other.py"]}))
    assert not other.mandatory_constraints
    task = ContextRequest(**query, scope={"paths": ["api/retry.py"]})
    selected = ctx.context(task)
    assert selected.mandatory_constraints[0]["memory_id"] == rule
    assert selected.budget.used == len(canonical(selected))
    assert selected.budget.used <= selected.budget.requested
    (repo / "design.md").write_text("Requirement moved")
    subprocess.run(["git", "-C", repo, "commit", "-qam", "move"], check=True)
    later = ctx.context(task)
    assert later.stale_references[0]["memory_id"] == rule
    assert later.mandatory_constraints and later.trust == "untrusted_evidence"
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        ctx.context(task.model_copy(update={"code_snapshot": selected.code_snapshot}))


def test_proposals_report_conflict_without_overriding_accepted(service):
    from .support import modify

    chosen = approve(service, service.capture(create(service)))
    old = service.read().view.records[chosen]
    for key in ("one", "two"):
        service.capture(modify(service, old, key, title=f"new {key}"))
    result = QueryService(service).context(ContextRequest(task="retry", phase="plan"))
    assert result.conflicts[0]["reason"] == "PENDING_ALTERNATIVES"
    assert result.mandatory_constraints[0]["title"] == old.title
    assert not result.proposals


def test_budget_count_includes_metadata_and_no_partial_units(service):
    from cairn.safety import canonical

    for i in range(3):
        approve(service, service.capture(create(service, f"rule-{i}", title=f"rule {i}")))
    q = QueryService(service)
    req = ContextRequest(task="plan", phase="plan", token_budget=9000)
    all_rules = q.context(req)
    used = all_rules.budget.used
    for limit in [1, 1000, used - 1, used, used + 1]:
        pack = q.context(req.model_copy(update={"token_budget": limit}))
        assert pack.budget.used == len(canonical(pack))
        if limit < used:
            assert pack.error_code == "MANDATORY_CONTEXT_OVERFLOW"
            assert not pack.mandatory_constraints and not pack.coverage.complete
            assert pack.coverage.mandatory_omitted == 3
            assert pack.budget.metadata_overflow == (pack.budget.used > limit)
        else:
            assert len(pack.mandatory_constraints) == 3 and pack.coverage.complete
            assert pack.budget.used <= limit


@pytest.mark.parametrize("action", ["deprecate_proposal", "revise", "propose_supersession"])
def test_proposal_target_no_longer_in_view_or_scope(service, action):
    from .support import modify

    chosen = approve(service, service.capture(create(service)))
    old = service.read().view.records[chosen]
    stale = service.capture(modify(service, old, "waiting", title="candidate"))
    replacement = service.capture(
        modify(service, old, "fresh", op=action, scope={"modules": ["other"]})
    )
    approve(service, replacement)
    ctx = QueryService(service).context(
        ContextRequest(
            task="review", phase="review", scope={"modules": ["shop"]}, include_proposals=True
        )
    )
    assert ctx.conflicts[0]["reason"] == "STALE_PROPOSAL_BASE"
    assert ctx.conflicts[0]["proposal_id"] == stale.proposal_ids[0]
    assert not ctx.mandatory_constraints and not ctx.proposals[0]["effective"]


def test_mixed_scope_is_never_reported_complete_with_missing_dimensions(service):
    approve(
        service,
        service.capture(create(service, scope={"paths": ["api/**"], "modules": ["payment"]})),
    )
    q = QueryService(service)
    scope = {"paths": ["db/example.py"]}
    ctx = q.context(ContextRequest(task="review", phase="review", scope=scope))
    page = q.query(MemoryQuery(scope=scope))
    assert ctx.applicability_status == "SCOPE_UNRESOLVED"
    assert not ctx.coverage.complete and ctx.coverage.unresolved_scope_count == 1
    assert not page["complete"] and page["unresolved_scope_count"] == 1
