"""Versioned pages use the same publication, failure and recovery boundaries as records."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from mcp import Client

from cairn.archives import Archives
from cairn.binding import bind
from cairn.errors import CairnError
from cairn.history import create_bundle, inspect_bundle
from cairn.pages import WikiGet, page_path
from cairn.safety import canonical
from cairn.service import MemoryService

from .support import draft, request
from .test_mcp import invoke, server

GET = WikiGet(page_id="retry")


def new_page(service, key="one", body="Keep the original ID.\n", **fields):
    # The record and page get published together. No pre-existing ID is needed.
    page = dict(
        op="create",
        page_id=GET.page_id,
        title="Retry",
        kind="workflow",
        scope={},
        sections=[dict(section_id="how", title="Steps", body=body)],
        references=[dict(operation_index=0, source_ids=["src"])],
    )
    page.update(fields)
    return request(
        service,
        key,
        operations=[dict(op="create", record=draft(service, "IMPLEMENTATION_FACT"))],
        wiki_changes=[page],
    )


def test_atomic_page_repair_offline_receipt_and_concurrent_replay(service):
    def interrupt(phase):
        if phase == "before_pg_commit":
            raise psycopg.OperationalError("simulated interruption")

    req = new_page(service)
    service.repair()
    result = MemoryService(service.bound, fault=interrupt).capture(req)
    assert result.durability == "COMMITTED" and result.projection_status == "PENDING"
    assert result.wiki_results[0].publication_status == "PUBLISHED"
    offline = MemoryService(service.bound, dsn="")
    assert result == offline.change_get("one") == offline.capture(req)
    with pytest.raises(CairnError, match="MEMORY_NOT_READY"):
        offline.wiki_get(GET)
    with service.db.connection() as conn:
        assert conn.execute(
            "SELECT count(*) FROM cairn_v1.wiki_pages WHERE store_id=%s",
            (service.db.store_id,),
        ).fetchone() == (0,)
    with ThreadPoolExecutor(max_workers=2) as pool:
        receipts = list(pool.map(lambda _: MemoryService(service.bound).capture(req), range(2)))
    # The due hint also becomes available once PostgreSQL is back.
    assert result.archive_due is None
    assert (
        receipts[0]
        == receipts[1]
        == result.model_copy(update={"projection_status": "READY", "archive_due": False})
    )
    got = service.wiki_get(GET)
    assert got["memory_revision"] == service.store.head() == result.memory_revision
    assert got["page"]["page_version"] == result.wiki_results[0].page_version
    assert got["page"]["references"][0]["memory_id"] == result.accepted_ids[0]


@pytest.mark.parametrize("corruption", ["missing", "version", "text"])
def test_wiki_get_refuses_divergent_projection_even_with_matching_watermark(
    service, corruption
):
    service.capture(new_page(service))
    original = service.wiki_get(GET)
    with service.db.connection() as conn:
        if corruption == "missing":
            conn.execute(
                "DELETE FROM cairn_v1.wiki_pages WHERE store_id=%s", (service.db.store_id,)
            )
        elif corruption == "version":
            conn.execute(
                "UPDATE cairn_v1.wiki_pages SET latest_page_version='stale' WHERE store_id=%s",
                (service.db.store_id,),
            )
        else:
            # A valid but different page, including a matching projected hash.
            state = service.db.wiki_state(conn, "dev", GET.page_id, service.store.head())
            changed = state.latest.model_copy(update={"title": "Changed"})
            conn.execute(
                "UPDATE cairn_v1.wiki_pages SET page_state=jsonb_set(page_state,'{latest,title}',to_jsonb(%s::text)),"
                "latest_page_version=%s WHERE store_id=%s",
                (changed.title, changed.page_version, service.db.store_id),
            )
    with pytest.raises(CairnError, match="MEMORY_NOT_READY"):
        service.wiki_get(GET)
    service.repair()
    assert service.wiki_get(GET) == original


def test_same_page_id_in_two_workspaces_pending_and_history_survive_archive(
    service, tmp_path, repo
):
    peer = MemoryService(bind(tmp_path / "peer", tmp_path / "home", repo, "shop", "wiki"))
    first = service.capture(new_page(service, body="First\n\n---\n正文\n"))
    with pytest.raises(CairnError, match="NOT_FOUND"):
        peer.wiki_get(GET)
    peer.capture(new_page(peer, "peer-copy", body="Peer only"))
    base = service.wiki_get(GET)
    page = base["page"]
    change = dict(
        page_id=GET.page_id,
        op="update",
        title="Waiting",
        kind="workflow",
        scope={},
        sections=[dict(section_id="how", title="Steps", body="Not approved")],
        references=[dict(operation_index=0, source_ids=["src"])],
        expected_page_version=page["page_version"],
    )
    req = request(
        service,
        "pending",
        operations=[dict(op="create", record=draft(service))],
        wiki_changes=[change],
    )
    pending = service.capture(req)
    latest = WikiGet(page_id=GET.page_id, view="latest")
    before = service.wiki_get(GET)
    assert before["page"] == page and service.wiki_get(latest)["current"] is False
    archive = Archives(service)
    job = archive.create("wiki")
    aid = job["archive_id"]
    assert job["verified"] and archive.verify(aid)["wiki_pages"] == 2
    manifest = json.loads((archive.root / aid / "manifest.json").read_text())
    assert manifest["coverage"]["wiki"] == "full, versioned pages"
    assert manifest["software_versions"]["source_schema"] == "2"
    assert manifest["external_references"] == page["references"][0]["sources"]
    target = tmp_path / "restored"
    assert archive.restore(aid, target)["status"] == "RESTORED"
    restored = MemoryService(bind(tmp_path / "fresh", target, repo, "shop", "dev"))
    restored_peer = MemoryService(bind(tmp_path / "second", target, repo, "shop", "wiki"))
    assert restored.wiki_get(GET) == before
    assert restored.wiki_get(latest) == service.wiki_get(latest)
    assert restored_peer.wiki_get(GET) == peer.wiki_get(GET)
    assert restored.change_get("pending") == pending
    path = page_path("dev", GET.page_id)
    for receipt in (first, pending):
        rev = receipt.memory_revision
        assert restored.store.read(rev)[path] == service.store.read(rev)[path]


def test_page_named_binding_in_legacy_store_is_not_workspace_metadata(service, tmp_path, repo):
    # S1 stores derive the project anchor from the workspace binding files.
    store = service.store
    head = store.head()
    project = json.loads(store.read(head)["project.json"])
    del project["base_code_commit"]
    store.publish(head, {"project.json": canonical(project)})
    service.capture(new_page(service, page_id="binding"))
    get = WikiGet(page_id="binding")
    before = service.wiki_get(get)
    archive = Archives(service)
    job = archive.create("legacy")
    target = tmp_path / "restored"
    assert archive.restore(job["archive_id"], target)["wiki_pages"] == 1
    fresh = MemoryService(bind(tmp_path / "rebound", target, repo, "shop", "dev"))
    assert fresh.wiki_get(get) == before


def test_archiving_checks_historical_page_identity_even_when_blob_reused(service):
    service.capture(new_page(service))
    store = service.store
    rev = store.head()
    data = store.read(rev)[page_path("dev", GET.page_id)]
    wrong = page_path("dev", "wrong-page")
    bad = store.publish(rev, {wrong: data})
    fixed = store.publish(bad, {wrong: None})
    with pytest.raises(CairnError, match="ARCHIVE_CORRUPT"):
        inspect_bundle(create_bundle(store, fixed), fixed, "shop")


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_discoverable_wiki_tool_and_server_owned_fields(service, tmp_path, mode):
    async def run():
        async with Client(
            server(tmp_path / "cfg"), mode=mode, read_timeout_seconds=20
        ) as client:
            tools = {t.name: t.input_schema for t in (await client.list_tools()).tools}
            assert "wiki_changes" in tools["change_capture"]["properties"]
            assert tools["wiki_get"]["additionalProperties"] is False
            await invoke(client, "wiki_get", GET.model_dump(), "NOT_FOUND")
            await invoke(
                client,
                "wiki_get",
                {"page_id": "retry", "workspace_id": "foreign"},
                "INVALID_REQUEST",
            )
            req = new_page(service).model_dump(mode="json")
            forged = dict(req["wiki_changes"][0], publication_status="PUBLISHED")
            await invoke(
                client, "change_capture", dict(req, wiki_changes=[forged]), "INVALID_REQUEST"
            )
            receipt = await invoke(client, "change_capture", req)
            read = await invoke(client, "wiki_get", {"page_id": "retry"})
            assert read["page"]["page_version"] == receipt["wiki_results"][0]["page_version"]
            await invoke(
                client, "wiki_get", {"page_id": "retry", "section_id": "absent"}, "NOT_FOUND"
            )

    asyncio.run(run())
