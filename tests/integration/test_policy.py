import json
import subprocess
import sys

import pytest

from cairn.binding import bind
from cairn.errors import CairnError
from cairn.service import MemoryService
from cairn.views import MAIN, channel_records

from .support import approve, create, draft, modify, request


def test_proposals_and_explicit_review(service):
    req = create(service)
    result = service.capture(req)
    assert result.knowledge_effect == "PROPOSED" and not result.accepted_ids
    first = service.read()
    assert not first.view.applicable(first.code)
    prop = service.proposal(result.proposal_ids[0])
    assert prop.record.lifecycle == "proposed"
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        service.review(prop.proposal_id, "a" * 64, first.revision, approve=True)
    service.capture(request(service, "noop", noop_reason="format"))
    with pytest.raises(CairnError, match="REVISION_CONFLICT"):
        service.review(prop.proposal_id, prop.proposal_digest, first.revision, approve=True)
    mid = approve(service, result)
    final = service.read()
    assert final.view.applicable(final.code)[mid].lifecycle == "accepted"
    assert not final.view.proposals
    assert service.capture(req).memory_revision == first.revision
    assert service.change_get("c1").proposal_ids == result.proposal_ids


def test_two_overlays_do_not_overwrite_main(service, repo, tmp_path):
    alt = MemoryService(bind(tmp_path / "cfg2", tmp_path / "home", repo, "shop", "other"))
    a = service.capture(create(service, publish_to="main"))
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        alt.change_get("c1")
    with pytest.raises(CairnError, match="NOT_FOUND"):
        alt.proposal(a.proposal_ids[0])
    mid = approve(service, a)
    for app in (service, alt):
        with pytest.raises(CairnError, match="REBASE_REQUIRED"):
            app.read()
        app.rebase(app.store.head(), a.code_snapshot.head_commit)
    old = service.read().view.records[mid]
    for i, app in enumerate((service, alt)):
        result = app.capture(modify(app, old, f"rev-{i}", title=f"Retry {i}"))
        assert approve(app, result) == mid
    assert service.read().view.records[mid].title == "Retry 0"
    assert alt.read().view.records[mid].title == "Retry 1"
    assert channel_records(service.read().files, MAIN)[mid] == old


def test_approval_rechecks_snapshot_and_sources(service, repo):
    change = create(service, publish_to="main")
    (repo / "scratch").write_text("dirty")
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        service.capture(change)
    pending = service.capture(create(service, publish_to="main"))
    with pytest.raises(CairnError, match="PROPOSAL_REQUIRED"):
        approve(service, pending)
    (repo / "scratch").unlink()
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        approve(service, pending)
    bad = draft(service)
    bad["sources"][0]["content_sha256"] = "0" * 64
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        service.capture(request(service, "bad", operations=[{"op": "create", "record": bad}]))
    assert service.store.head() == pending.memory_revision


def test_exact_facts_and_qualified_lesson(service, repo):
    fact = service.capture(create(service, kind="IMPLEMENTATION_FACT"))
    lesson = service.capture(
        create(service, "lesson", kind="LESSON", conditions=["after timeout"])
    )
    first = service.read()
    assert set(first.view.applicable(first.code)) == {*fact.accepted_ids, *lesson.accepted_ids}
    (repo / "new.py").write_text("change")
    state = service.read()
    assert set(state.view.applicable(state.code)) == set(lesson.accepted_ids)


def test_supersede_and_retire(service):
    old = approve(service, service.capture(create(service)))
    previous = service.read().view.records[old]
    replacement = service.capture(
        modify(service, previous, "new", op="propose_supersession", title="v2")
    )
    assert service.read().view.records[old] == previous
    new = approve(service, replacement)
    state = service.read()
    assert state.view.records[old].lifecycle == "superseded"
    assert list(state.view.applicable(state.code)) == [new]
    assert state.view.records[new].relations[0].target_id == old
    retire = service.capture(
        modify(service, state.view.records[new], "close", op="deprecate_proposal")
    )
    approve(service, retire)
    assert not service.read().view.applicable(state.code)


def test_change_identity_and_scope(service):
    a = request(service, noop_reason="No behavior change")
    first = service.capture(a)
    for field in ("project_id", "workspace_id"):
        with pytest.raises(CairnError, match="SCOPE_DENIED"):
            service.capture(a.model_copy(update={field: "foreign"}))
    with pytest.raises(CairnError, match="IDEMPOTENCY_KEY_REUSED"):
        service.capture(a.model_copy(update={"idempotency_key": "new-key"}))
    assert service.store.head() == first.memory_revision


def test_management_cli(service, tmp_path):
    cmd = [sys.executable, "-m", "cairn.cli", "--config", str(tmp_path / "cfg")]

    def run(*args, data=None):
        return json.loads(subprocess.check_output([*cmd, *args], input=data, text=True))

    assert run("migrate")["schema_version"] == 3
    assert run("source", "design.md")["repo"] == "shop"
    receipt = run("capture", "-", data=create(service).model_dump_json())
    assert receipt == run("change-get", "c1")
    proposal = receipt["proposal_ids"][0]
    item = run("proposal", "show", proposal)
    event = run(
        "proposal",
        "reject",
        proposal,
        "--digest",
        item["proposal_digest"],
        "--expected-revision",
        receipt["memory_revision"],
    )
    assert event["decision"] == "rejected" and not service.read().view.records


def test_valid_code_reference_is_not_a_business_approval(service):
    data = draft(service)
    data["sources"][0]["kind"] = "code"
    pending = service.capture(request(service, operations=[{"op": "create", "record": data}]))
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        approve(service, pending)
    assert service.store.head() == pending.memory_revision


def test_invalid_batch_is_atomic_and_reasons_are_scanned(service):
    one = draft(service, kind="IMPLEMENTATION_FACT")
    invalid = draft(service, kind="BUSINESS_RULE")
    invalid["sources"][0]["path"] = "missing.txt"
    req = request(service, operations=[{"op": "create", "record": r} for r in (one, invalid)])
    base = service.store.head()
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        service.capture(req)
    with pytest.raises(CairnError, match="SECRET_DETECTED"):
        service.capture(request(service, noop_reason='test password="simulated_value"'))
    assert service.store.head() == base and not service.read().view.records


def test_new_project_does_not_inherit_binding_or_receipts(service, repo, tmp_path):
    import subprocess

    service.capture(create(service, kind="IMPLEMENTATION_FACT"))
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", repo, other], check=True)
    peer = MemoryService(bind(tmp_path / "peer", tmp_path / "home", other, "other", "dev"))
    with pytest.raises(CairnError, match="NOT_FOUND"):
        peer.change_get("c1")
    assert not peer.read().view.records
    req = request(peer, noop_reason="format").model_copy(update={"project_id": "other"})
    assert peer.capture(req).project_id == "other"
    assert service.change_get("c1").project_id == "shop"


def test_stale_approval_cannot_overwrite_newer_record(service):
    mid = approve(service, service.capture(create(service)))
    original = service.read().view.records[mid]
    one = service.capture(modify(service, original, "first", title="first"))
    two = service.capture(modify(service, original, "second", title="second"))
    approve(service, two)
    with pytest.raises(CairnError, match="REVISION_CONFLICT"):
        approve(service, one)
    assert service.read().view.records[mid].title == "second"


@pytest.mark.parametrize("retire", [False, True])
def test_workspace_rule_not_inherited_on_sibling_history(service, repo, retire):
    import subprocess

    def git(*args):
        return subprocess.check_output(["git", "-C", repo, *args], text=True).strip()

    if retire:
        mid = approve(service, service.capture(create(service)))
    git("checkout", "-q", "-b", "first")
    git("commit", "-qm", "branch-specific decision", "--allow-empty")
    if retire:
        pending = service.capture(
            modify(service, service.read().view.records[mid], "retire", op="deprecate_proposal")
        )
        approve(service, pending)
        assert service.read().view.records[mid].lifecycle == "deprecated"
    else:
        mid = approve(service, service.capture(create(service)))
    assert mid in service.read().view.records
    git("checkout", "-q", "main")
    git("checkout", "-q", "-b", "sibling")
    git("commit", "-qm", "other decision", "--allow-empty")
    with pytest.raises(CairnError, match="REBASE_REQUIRED"):
        service.read()


@pytest.mark.parametrize("preserve", [True, False])
def test_relation_can_add_verified_sources_after_later_commit(service, repo, preserve):
    import subprocess

    mid = approve(service, service.capture(create(service)))
    old = service.read().view.records[mid]
    subprocess.run(
        ["git", "-C", repo, "commit", "--allow-empty", "-qm", "add implementation"], check=True
    )
    fact = service.capture(create(service, "code", kind="IMPLEMENTATION_FACT")).accepted_ids[0]
    fresh = draft(service)["sources"][0]
    retained = old.sources[0].model_dump() if preserve else fresh
    source = {**fresh, "source_id": "extra"}
    relation = {"type": "implemented_by", "target_id": fact, "source_ids": ["extra"]}
    req = modify(
        service, old, "edge", "add_relation", sources=[retained, source], relations=[relation]
    )
    approve(service, service.capture(req))
    updated = service.read().view.records[mid]
    assert updated.body == old.body and updated.relations[0].target_id == fact
    assert updated.sources[0].code_commit == retained["code_commit"]
    (repo / "scratch").write_text("fact now stale")
    approve(service, service.capture(modify(service, updated, "retire", "deprecate_proposal")))
    assert service.read().view.records[mid].lifecycle == "deprecated"


@pytest.mark.parametrize("target", ["main", "workspace"])
def test_dirty_snapshot_cannot_replace_wider_lesson(service, repo, target):
    req = create(service, kind="LESSON", publish_to=target, conditions=["retry"])
    result = service.capture(req)
    if target == "main":
        mid = approve(service, result)
        service.rebase(service.store.head(), req.code_snapshot.head_commit)
    else:
        mid = result.accepted_ids[0]
    old = service.read().view.records[mid]
    (repo / "scratch").write_text("dirty")
    for op in ("revise", "deprecate_proposal", "propose_supersession"):
        with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
            service.capture(modify(service, old, "edit", op, conditions=["retry"]))
    (repo / "scratch").unlink()
    clean = service.read()
    assert clean.view.applicable(clean.code)[mid] == old
