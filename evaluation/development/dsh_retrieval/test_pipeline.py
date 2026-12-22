"""Synthetic client-to-reader contract with an in-memory projection, no PostgreSQL or GPU."""

import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from diagnose import projection, registry, visible
from holdout import cut, freeze, select
from measure import measure
from test_holdout import fixture

from cairn.atlas_session import WorkerSession
from cairn.binding import bind
from cairn.dsh_history import collect
from cairn.dsh_reader import Reader, listener
from cairn.dsh_recall import Recall, recall
from cairn.evidence import TrustedRetrievalScope
from cairn.index_view import index_view
from cairn.models import MemoryRecord
from cairn.safety import digest
from cairn.service import MemoryService


def test_two_node_processes_use_one_lexical_reader_and_match_rank_projection(
    tmp_path, monkeypatch
):
    mirror = tmp_path / "source"
    tip = fixture(mirror)
    freeze(
        select(mirror, "pytest", tip, windows=(4,), history=2, sample=3), tmp_path / "inputs"
    )
    repo = tmp_path / "workspace"
    head = cut(mirror, tmp_path / "inputs", repo)["base"]
    config = tmp_path / "config"
    service = MemoryService(bind(config, tmp_path / "home", repo, "example", "test"))
    revision = service.store.head()
    base = service._snapshot(revision, service.store.read(revision))
    drafts = collect(repo, "example", head, "src/_pytest", "testing", 2).drafts
    records = {
        str(i): MemoryRecord(
            **d.model_dump(),
            memory_id=str(i),
            validation_state="source_checked",
            lifecycle="accepted",
            applicability={"channel": "main"},
            change_id="example",
            created_at="2025-01-01T00:00:00+00:00",
            author="owner",
            code_commit=head,
        )
        for i, d in enumerate(drafts)
    }
    fixture_state = replace(base, view=replace(base.view, records=records))
    monkeypatch.setattr(service, "read", lambda: fixture_state)
    monkeypatch.setattr(service, "db", SimpleNamespace(links=lambda *args: []))
    monkeypatch.chdir(repo)
    view = index_view(service.bound, fixture_state)
    groups = registry(view)
    scope = TrustedRetrievalScope(
        revision, view.fingerprint, tuple(groups.values()), base.code.fingerprint
    )
    with (
        tempfile.TemporaryDirectory(dir="/tmp") as folder,
        closing(WorkerSession(measure=True)) as worker,
    ):
        reader = Reader(service, config, "lexical", worker)
        address = Path(folder) / "test"
        with listener(address, repo) as server, ThreadPoolExecutor(max_workers=1) as executor:
            server.settimeout(4)

            def once():
                peer, _ = server.accept()
                with peer:
                    peer.sendall(reader.reply(peer))

            for i, question in enumerate(
                ("src/_pytest/run.py", "Watch operation3 in src/_pytest/watch.py"), 1
            ):
                request = Recall(task=question, details=True)
                real = recall(service, request, repo, host_json=True, retrieval="lexical")
                replay = projection(repo, scope, groups, request, real["memory"], None, False)
                assert real["display"] == replay and visible(replay)
                case = dict(id=f"task-{i}", task=question, task_hash=digest(question))
                task = executor.submit(once)
                row = measure(
                    case,
                    "lexical",
                    address,
                    head,
                    revision,
                    {r.title for r in records.values()},
                )
                task.result(timeout=5)
                assert row["visible"] == visible(replay)
                assert row["view_sha256"] == digest(replay)
                assert row["counters"]["reader"]["ordinal"] == i
                assert row["counters"]["reader"]["history_reused"] == (i - 1) * len(records)
                assert row["prompt_bytes"] > row["json_bytes"] > 0
        assert len(reader.turns) == 2 and not address.exists()
