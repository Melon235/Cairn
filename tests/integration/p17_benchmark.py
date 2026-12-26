"""Paired wall-clock comparisons. No credentials, model calls or private task material."""

import json
import statistics
import time
from collections import defaultdict

from cairn.binding import bind
from cairn.dsh_history import publish
from cairn.dsh_recall import Recall, recall
from cairn.git import git
from cairn.history_index import build
from cairn.models import Draft
from cairn.safety import digest
from cairn.service import MemoryService

from .p17_product import START, checkout

TASK = Recall(task="Recover change_capture receipt after an interrupted capture", details=True)


def observe(service, indexed, *, task=TASK, inputs=("src", "tests", 1800)):
    root = service.bound.repo
    start = time.perf_counter_ns()
    if indexed:
        report = build(service.bound, *inputs)
    else:
        report = publish(service, *inputs)
    elapsed = time.perf_counter_ns()
    answer = recall(service, task, root)
    done = time.perf_counter_ns()
    # All additional correctness checks are outside the timed operation.
    assert answer["revision"] == report["memory_revision"] == service.store.head()
    assert answer["head"] == report["head"] and answer["evidence"]
    # Cairn may paginate by design. Compare the partial flag and every offered locator too.
    assert isinstance(answer["partial"], bool)
    state = service.read()
    active = sorted(state.view.applicable(state.code).values(), key=lambda r: r.title)
    facts = [digest(r.model_dump(include=set(Draft.model_fields))) for r in active]
    assert digest(facts) == report["facts_sha256"] and len(facts) == report["files"]
    assert all(
        r.validation_state == "source_checked"
        and r.applicability.snapshot == state.code.fingerprint
        and r.applicability.workspace_id == service.bound.workspace_id
        for r in active
    )
    records = state.view.records
    for note in answer["evidence"] + answer.get("more", []):
        assert records[note["id"]].record_version == note["version"]
        # Identifiers and creation timestamps are local to each independent database.
        note["id"] = digest(records[note["id"]].model_dump(include=set(Draft.model_fields)))
        del note["version"]
    del answer["revision"]
    assert len(report["receipts"]) == (report["created"] + 31) // 32
    result = {
        k: v for k, v in report.items() if k not in {"memory_revision", "receipts", "reused"}
    }
    timings = [round((elapsed - start) / 1e6, 1), round((done - elapsed) / 1e6, 1)]
    return result, answer, report.get("reused", False), timings


def steps(repo):
    yield "cold"
    yield "repeat"
    for phase, path in [("edit", "cli"), ("branch", "service")]:
        if phase == "branch":
            git(repo, "checkout", "-q", "--detach", START)
        with (repo / f"src/cairn/{path}.py").open("a") as file:
            file.write("\n\ndef lookup_capture_receipt():\n    return None\n")
        git(repo, "commit", "-qam", "Add a receipt locator in the test checkout")
        yield phase
    git(repo, "checkout", "-q", "--detach", START)
    yield "return"


def test_paired_benchmark(tmp_path):
    samples = defaultdict(list)
    for trial in range(5):
        root = tmp_path / str(trial)
        root.mkdir()
        repo = root / "repo"
        checkout(repo)
        owners = {
            name: MemoryService(bind(root / f"{name}.cfg", root / name, repo, "cairn", "bench"))
            for name in ("original", "candidate")
        }
        owners["original"].db.migrate()
        for i, phase in enumerate(steps(repo)):
            pair = {}
            for name in list(owners)[:: -1 if (trial + i) % 2 else 1]:
                report, answer, reused, times = observe(owners[name], name == "candidate")
                assert reused == (name == "candidate" and phase in ("repeat", "return"))
                assert report["created"] == (
                    0 if phase in ("repeat", "return") else report["files"]
                )
                pair[name] = report, answer
                samples[phase, name].append(times)
            assert pair["original"] == pair["candidate"]
            print(
                "PAIR",
                trial,
                phase,
                report["files"],
                *(samples[phase, name][-1] for name in owners),
                flush=True,
            )
    results(samples)


def results(samples):
    for (phase, name), pairs in sorted(samples.items()):
        totals = [round(sum(p), 1) for p in pairs]
        print(
            "RESULT",
            json.dumps(
                dict(
                    phase=phase,
                    name=name,
                    samples=pairs,
                    import_ms=statistics.median(p[0] for p in pairs),
                    total_ms=statistics.median(totals),
                ),
                sort_keys=True,
            ),
            flush=True,
        )
