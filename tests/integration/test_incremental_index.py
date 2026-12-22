"""Real control database, deterministic Atlas wire double with independent stored documents."""

from pathlib import Path

import pytest
from psycopg.types.json import Jsonb

from cairn import atlas
from cairn.context import QueryService
from cairn.errors import CairnError
from cairn.evidence import WikiEntry, publication, sync
from cairn.safety import digest

from .support import approve, create, modify, request
from .test_index import adapter as adapter
from .test_pages import page, record_ref
from .test_wiki_evidence import GET, QUERY, publish
from .test_wiki_evidence import wire as wire


def read(service):
    with service.db.connection() as conn:
        return publication(service.db, conn)


def counts(result, built, reused):
    assert result["built_documents"] == built
    assert result["reused_documents"] == reused
    assert result["documents"] == built + reused


def edit(service, rule, key, **values):
    previous = service.wiki_get(GET)["page"]["page_version"]
    update = page(record_ref(rule), version=previous)
    update.update(values)
    return service.capture(request(service, key, wiki_changes=[update])).wiki_results[0]


def test_recheck_no_reexport_then_reuse_sibling_through_multiple_versions(service, wire):
    rule, _ = publish(service)
    first = sync(service)
    counts(first, 4, 0)
    old = read(service)
    assert all("origin" not in e.model_dump() for e in old.entries.values())
    folders = list((service.store.directory / "exports").iterdir())
    again = sync(service)
    counts(again, 0, 4)
    assert wire.history[-1]["directory"] is None and not wire.history[-1]["manifest"]
    assert set(wire.history[-1]["reuse"]) == set(old.entries)
    assert read(service) == old
    service.capture(request(service, "empty", noop_reason="Formatting"))
    fresh = sync(service)
    counts(fresh, 0, 4)
    assert fresh["generation"] == first["generation"]
    assert fresh["indexed_memory_revision"] == service.store.head() != old.revision
    assert list((service.store.directory / "exports").iterdir()) == folders

    for n in (1, 2):
        sections = page(record_ref(rule))["sections"]
        sections[0]["body"] = f"Revised identity {n}"
        result = edit(service, rule, f"edit{n}", sections=sections)
        assert service.wiki_get(GET)["index_status"] == "NOT_INDEXED"
        counts(sync(service), 1, 3)
        sent = wire.history[-1]
        assert len(sent["manifest"]) == 1 and len(sent["reuse"]) == 3
        assert len(list(Path(sent["directory"]).iterdir())) == 1
        new = read(service)
        assert new.generation != old.generation
        for e in new.entries.values():
            if isinstance(e, WikiEntry):
                assert e.page_version == result.page_version
                if e.section_id == "identity":
                    assert e.origin is None
                    continue
            assert e.origin.generation == old.generation
        assert service.wiki_get(GET)["index_status"] == "READY"
        pack = QueryService(service).context(QUERY)
        assert not pack.degradation_reasons
        assert len(pack.wiki_context) == 2
        assert all(s["page_version"] == result.page_version for s in pack.wiki_context)
        assert {s["body"] for s in pack.wiki_context} == {part["body"] for part in sections}
        assert (
            set(wire.history[-1]["documents"]) == sent["manifest"].keys() | sent["reuse"].keys()
        )
    edit(service, rule, "rename", title="New title")
    counts(sync(service), 2, 2)
    counts(sync(service, full=True), 4, 0)
    assert all(e.origin is None for e in read(service).entries.values())


@pytest.mark.parametrize("fault", ["missing", "parent", "child"])
def test_bad_reuse_cannot_advance_last_good_mapping(service, wire, fault):
    rule, _ = publish(service)
    sync(service)
    original = read(service)
    edit(service, rule, "edit", title="Replacement")
    name = next(k for k, v in original.entries.items() if not isinstance(v, WikiEntry))
    if fault == "missing":
        del wire.stored[name]
    elif fault == "parent":
        parents = wire.stored[name]["parents"]
        parents[next(iter(parents))] = "0" * 64
    else:
        wire.stored[name]["hits"]["hit"]["sha256"] = "0" * 64
    with pytest.raises(CairnError, match="INDEX_UNAVAILABLE"):
        sync(service)
    assert read(service) == original
    assert service.wiki_get(GET)["index_status"] == "NOT_INDEXED"
    counts(sync(service, full=True), 4, 0)
    assert service.wiki_get(GET)["index_status"] == "READY"


def test_cross_generation_substitution_rejected_and_full_rebuild_available(service, wire):
    rule, _ = publish(service)
    sync(service)
    edit(service, rule, "new", title="Changed")
    sync(service)
    mapping = read(service).model_dump(mode="json")
    item = next(e for e in mapping["entries"].values() if e.get("origin"))
    item["origin"]["generation"] = "a" * 64
    with service.db.connection() as conn:
        conn.execute(
            "UPDATE cairn_v1.evidence SET mapping=%s,mapping_hash=%s WHERE store_id=%s",
            (Jsonb(mapping), digest(mapping), service.db.store_id),
        )
    before = len(wire.history)
    result = QueryService(service).context(QUERY)
    assert not result.supporting_documents and result.degradation_reasons == [
        "INDEX_UNAVAILABLE"
    ]
    with pytest.raises(CairnError, match="INDEX_UNAVAILABLE"):
        sync(service)
    assert len(wire.history) == before
    counts(sync(service, full=True), 4, 0)


def test_changed_and_retired_memory_never_alias_old_revisions(service, adapter):
    counts(sync(service), 0, 0)
    receipt = service.capture(create(service, kind="LESSON", conditions=["Lost reply"]))
    counts(sync(service), 1, 0)
    (mid,) = receipt.accepted_ids
    original = service.read().view.records[mid]
    service.capture(create(service, "add", kind="LESSON", conditions=["Other"]))
    counts(sync(service), 1, 1)
    # A metadata-only revision still has a different record identity.
    service.capture(
        modify(
            service,
            original,
            "fix",
            scope={"modules": ["ingestion"]},
            conditions=["Lost reply"],
        )
    )
    counts(sync(service), 1, 1)
    active = service.read().view.records[mid]
    approve(
        service, service.capture(modify(service, active, "retire", op="deprecate_proposal"))
    )
    counts(sync(service), 0, 1)
    assert mid not in [e.memory_id for e in read(service).entries.values()]


@pytest.mark.parametrize("change", ["backend", "pipeline"])
def test_dependency_change_forces_a_fresh_build(service, wire, monkeypatch, change):
    publish(service)
    old = sync(service)
    if change == "backend":
        monkeypatch.setattr(atlas, "backend", lambda: "c" * 64)
    else:
        monkeypatch.setattr(atlas, "PIPELINE", "c" * 64)
    replacement = sync(service)
    assert replacement["generation"] != old["generation"]
    counts(replacement, 4, 0)
    assert wire.history[-1]["reuse"] == {}
