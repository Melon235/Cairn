"""Same project, current facts, authoritative constraints, and competing writers."""

import pytest

from cairn.dsh_detail import DetailRequest, read_detail
from cairn.dsh_recall import recall
from cairn.errors import CairnError
from cairn.first_contact import Pins, Reader, search
from cairn.git import commit as head
from cairn.safety import canonical
from tests.integration.p18_boundaries import (
    CHECK,
    OTHER,
    SOURCE,
    TEST,
    approve,
    commit,
    index,
    modify,
    proposal,
    request,
)
from tests.integration.p18_boundaries import project as project  # re-export pytest fixture


def get(project, req, previous=None):
    repo, _, service = project
    pins = Pins(
        project="shop",
        workspace="p17",
        head=head(repo),
        revision=service.store.head(),
        scope=req.scope,
        previous=previous,
    )
    data = search(service, req, repo, pins=pins)
    assert len(canonical(data["display"])) <= req.max_bytes
    return data


def test_live_policy_and_ambiguous_replacement(project):
    repo, cfg, service = project
    rule = proposal(service, "rule", conditions=["Network down."], exceptions=["No replay."])
    rid = approve(service, service.capture(rule))
    initial = service.read().view.records[rid]
    lesson = proposal(
        service,
        "note",
        "LESSON",
        title="Lookup receipt",
        body="Read a receipt first.",
        conditions=["After a loss."],
    )
    service.capture(lesson)
    one = modify(service, initial, "proposal1", body="Pending change.")
    assert service.capture(one).proposal_ids
    result = get(project, request())
    view = result["display"]
    assert "Pending change." not in str(view)
    (live,) = view["rules"]
    assert (live["text"], live["conditions"], live["exceptions"]) == (
        initial.body,
        list(initial.conditions),
        list(initial.exceptions),
    )
    assert [r["kind"] for r in view["evidence"]][:2] == ["LESSON", "IMPLEMENTATION_FACT"]
    miss = get(project, request(task="find parse_constellation"))["display"]
    assert miss["rules"] == view["rules"] and miss["minimum"][0]["action"] == "RUN"
    assert all(r["kind"] != "IMPLEMENTATION_FACT" for r in miss["evidence"])
    with pytest.raises(CairnError, match="MANDATORY_CONTEXT_OVERFLOW"):
        get(project, request(max_bytes=512))
    other = modify(service, initial, "proposal2", body="Conflicting proposal.")
    assert service.capture(other).proposal_ids
    with pytest.raises(CairnError, match="MEMORY_NOT_READY"):
        get(project, request())


def test_scope_detail_and_obsolete_results(project):
    repo, cfg, service = project
    rule = proposal(service, "rule", scope={"paths": [SOURCE]})
    rid = approve(service, service.capture(rule))
    with pytest.raises(CairnError, match="MEMORY_NOT_READY"):
        get(project, request())
    req = request(scope={"paths": [SOURCE]})
    host = get(project, req)
    assert [r["id"] for r in host["memory"]["rules"]] == [rid]
    (item,) = host["memory"]["evidence"]
    assert item["title"] == SOURCE
    detail = DetailRequest(
        id=item["id"],
        version=item["version"],
        scope=req.scope,
        snapshot=host["memory"]["snapshot"],
        revision=host["memory"]["revision"],
    )
    body = read_detail(service, detail, repo)
    assert not body["authority"] and "lookup_receipt" in body["text"]
    other = request(scope={"paths": [OTHER]})
    assert SOURCE not in str(get(project, other)["display"])
    with pytest.raises(CairnError, match="NOT_FOUND"):
        read_detail(service, detail.model_copy(update={"scope": other.scope}), repo)
    explicit = request(scope={"paths": [SOURCE]}, intents=["lookup_receipt"])
    direct = get(project, explicit)
    assert direct["retrieval"]["decision"] == "DIRECT"
    assert (
        direct["display"]
        == recall(service, explicit, repo, retrieval="lexical", host_json=True)["display"]
    )
    (repo / SOURCE).write_text("def replacement(): pass\n")
    (repo / TEST).write_bytes(CHECK + b"\n")
    dirty = get(project, req)["display"]
    assert dirty["rules"] == host["display"]["rules"] and not dirty["evidence"]
    assert dirty["minimum"][0]["action"] == "REVIEW_SOURCE"
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        read_detail(service, detail, repo)
    commit(repo, "Real source and required check changed")
    previous = head(repo)
    index(repo, cfg)
    assert "lookup_receipt" not in str(get(project, req))
    assert (
        get(project, request(task="继续", scope={"paths": [SOURCE]}), previous)["display"][
            "evidence"
        ][0]["title"]
        == SOURCE
    )
    assert SOURCE not in str(get(project, other, previous)["display"])
    (repo / SOURCE).write_text("def moved(): pass\n")
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        get(project, req, previous)


@pytest.mark.parametrize("race", ["code", "memory"])
def test_reader_mutation(project, monkeypatch, race):
    repo, _, service = project
    retrieve = Reader.retrieve

    def interfere(self, text, scope):
        original = retrieve(self, text, scope)
        if race == "code":
            (repo / SOURCE).write_text("def moved(): pass\n")
            commit(repo, "Code changed during selection")
        else:
            service.capture(proposal(service, "race"))
        return original

    monkeypatch.setattr(Reader, "retrieve", interfere)
    with pytest.raises(
        CairnError, match="VERSION_UNRESOLVED" if race == "code" else "REVISION_CONFLICT"
    ):
        get(project, request())
