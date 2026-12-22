"""Opt-in local benchmark. Requires the same disposable stack as test-atlasrag-integration."""

import asyncio
import json
import os
import statistics
import tempfile
from pathlib import Path
from time import perf_counter

from mcp import Client

from cairn import atlas
from cairn.binding import bind
from cairn.evidence import publication, sync
from cairn.pages import WikiGet
from cairn.safety import canonical
from cairn.service import MemoryService
from tests.conftest import vcs
from tests.integration.support import create, request
from tests.integration.test_mcp import invoke, server
from tests.integration.test_pages import accepted_rule, page, record_ref
from tests.integration.test_wiki_evidence import QUERY


def emit(**data):
    print(json.dumps(data, sort_keys=True), flush=True)


def seed(root):
    repo = root / "code"
    repo.mkdir()
    vcs(repo, "init", "-q", "-b", "main")
    vcs(repo, "config", "user.name", "Cairn Test")
    vcs(repo, "config", "user.email", "test@example.invalid")
    (repo / "design.md").write_text(
        "Keep the batch ID on retry. Each attempt is separate.\n"
        "After timeout poll for completion before retry. Never retry a cancelled batch.\n"
    )
    vcs(repo, "add", "design.md")
    vcs(repo, "commit", "-qm", "contract")
    service = MemoryService(bind(root / "cfg", root / "home", repo, "shop", "dev"))
    service.db.migrate()
    rule = accepted_rule(service)
    service.capture(
        create(
            service,
            "lesson",
            kind="LESSON",
            title="Lost reply",
            conditions=["After an import timeout"],
            exceptions=["Cancelled batch"],
            body="Poll for completion before retry.",
        )
    )
    service.capture(
        request(service, "guide", wiki_changes=[page(record_ref(rule), body=rule.body)])
    )
    return service, rule


def measure_sync(service, label, previous):
    started = perf_counter()
    result = sync(service)
    elapsed = perf_counter() - started
    with service.db.connection() as conn:
        entries = publication(service.db, conn).entries
    revisions = {entry.document.revision_id for entry in entries.values()}
    assert len(revisions) == result["documents"] == 4
    emit(
        sync=label,
        seconds=round(elapsed, 3),
        **result,
        new_revisions=len(revisions - previous),
        same_revisions=len(revisions & previous),
    )
    return revisions


async def run(root):
    assert atlas.configured() and not os.getenv("CAIRN_RERANK_ENV")
    service, rule = seed(root)
    first = measure_sync(service, "initial", set())
    params = server(root / "cfg")
    params.env["CAIRN_ATLAS_TIMINGS"] = "1"
    params.env.update(
        {
            k: os.environ[k]
            for k in (*atlas.VARIABLES, "HF_HOME", "CUDA_VISIBLE_DEVICES")
            if k in os.environ
        }
    )
    timings = []
    async with Client(params, read_timeout_seconds=220) as client:
        for i, task in enumerate(
            [
                QUERY.task,
                "Lost reply on batch retry",
                QUERY.task,
                "Poll for completion after timeout",
                QUERY.task,
            ]
        ):
            if i == 4:
                same = measure_sync(service, "unchanged", first)
                before = service.wiki_get(WikiGet(page_id="retry"))["page"]
                update = page(record_ref(rule), body=rule.body, version=before["page_version"])
                update["sections"][1]["body"] = "Poll for completion before retry."
                service.capture(request(service, "edit", wiki_changes=[update]))
                measure_sync(service, "one_section", same)
                after = await invoke(client, "wiki_get", {"page_id": "retry"})
                assert (
                    after["index_status"] == "READY"
                    and after["page"]["sections"] == update["sections"]
                )
            start = perf_counter()
            pack = await invoke(
                client, "context_get", dict(QUERY.model_dump(mode="json"), task=task)
            )
            elapsed = perf_counter() - start
            timings.append(elapsed)
            sections = {s["section_id"]: s["body"] for s in pack["wiki_context"]}
            emit(
                query=i,
                seconds=round(elapsed, 3),
                bytes=len(canonical(pack)),
                sections=list(sections),
                parents=len(pack["supporting_documents"]),
                coverage=pack["coverage"],
                reasons=pack["degradation_reasons"],
                profile=pack.get("retrieval_timings"),
            )
            assert (
                pack["retrieval_mode"] == "STRUCTURED+HYBRID"
                and not pack["degradation_reasons"]
            )
            assert pack["coverage"]["complete"] and pack["budget"]["used"] == len(
                canonical(pack)
            )
            assert [r["memory_id"] for r in pack["mandatory_constraints"]] == [rule.memory_id]
            assert pack["lessons"][0]["exceptions"] == ["Cancelled batch"]
            assert sections["attempt"] == (
                "Each attempt is separate." if i < 4 else update["sections"][1]["body"]
            )
            assert all(doc["ordering"] == "RERANKER" for doc in pack["supporting_documents"])
    emit(
        first_seconds=round(timings[0], 3),
        warm_median_seconds=round(statistics.median(timings[1:4]), 3),
        after_update_seconds=round(timings[4], 3),
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="cairn-maintenance-") as tmp:
        asyncio.run(run(Path(tmp)))
