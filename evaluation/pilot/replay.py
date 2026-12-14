"""Execute the same evidence checklist on four bounded views. No oracle access."""

import argparse
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from cairn import atlas
from cairn.context import ContextRequest, QueryService
from cairn.evidence import Document, Evidence, Retrieved, _identity, markdown
from cairn.safety import canonical, digest, sha

from .collect import allowed, verify_result, write
from .history import History
from .workload import BUDGET, REPEATS, TASKS

FILES = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z0-9_]+\.(?:py|js|css|html))\b")


def read(path):
    return json.loads(path.read_bytes())


def solve(observed):
    """Fixed deterministic checklist and file-name extractor. No code generation."""
    rules = []
    files = set()
    for key, title, body in observed:
        if title.startswith("ENGINEERING_CONVENTION · "):
            rules.append(key)
        files.update(FILES.findall(title + "\n" + body))
    return {"rules": sorted(rules), "files": sorted(files), "seen": [k for k, t, b in observed]}


def raw(ranking, records):
    docs = []
    observed = []
    # The baseline gets whole matched source spans, including their file,
    # historical commit and header, even when only a child fragment matched.
    for key in dict.fromkeys(ranking):
        record = records[key]
        docs.append(
            dict(
                title=record.title,
                body=record.body,
                sources=[s.model_dump() for s in record.sources],
            )
        )
        if len(canonical(docs)) > BUDGET:
            docs.pop()
            continue
        observed.append((key, record.title, record.body))
    return dict(
        **solve(observed),
        used=len(canonical(docs)),
        complete=len(docs) == len(set(ranking)),
        error=None,
        linked=0,
        navigation=0,
        stale_references=0,
    )


class ReplayEvidence:
    """Replay exactly one previously validated ranking in its original scope."""

    def __init__(self, history, task, query):
        self.history = history
        self.task = task
        self.query = query
        self.called = False

    def retrieve(self, query, scope):
        history = self.history
        assert query == self.task["query"] and not self.called
        self.called = True
        assert scope.revision == history.revision and scope.view_hash == history.view
        expected = [history.records[k] for k in self.query["keys"]]
        assert sorted(scope.records, key=lambda r: r.memory_id) == sorted(
            expected, key=lambda r: r.memory_id
        )
        result = Retrieved.model_validate(self.query["result"])
        docs = []
        for parent, key in zip(result.evidence, self.query["labels"], strict=True):
            r = history.records[key]
            docs.append(
                {
                    **parent.model_dump(mode="json"),
                    "memory_id": r.memory_id,
                    "record_version": r.record_version,
                    "sources": [s.model_dump(mode="json") for s in r.sources],
                    "ordering": result.ordering,
                    "dense_hits": result.dense_hits,
                    "bm25_hits": result.bm25_hits,
                    "trust": "untrusted_evidence",
                }
            )
        return Evidence(scope.revision, (), "STRUCTURED+HYBRID", tuple(docs))


def typed(arm, history, task, query):
    port = ReplayEvidence(history, task, query)
    service = QueryService(history.service, port)
    service.relations = arm == "C"
    service.wiki = arm == "D"
    pack = service.context(
        ContextRequest(
            phase="plan",
            task=task["query"],
            scope={"modules": task["modules"]},
            token_budget=BUDGET,
        )
    )
    assert port.called and pack.code_snapshot.head_commit == task["before"]
    assert not pack.degradation_reasons and pack.budget.used == len(canonical(pack)) <= BUDGET
    assert pack.error_code in (None, "MANDATORY_CONTEXT_OVERFLOW")
    reverse = {mid: k for k, mid in history.ids.items()}
    observed = []
    for row in [*pack.mandatory_constraints, *pack.implementation_facts, *pack.concepts]:
        key = reverse[row["memory_id"]]
        assert key in query["keys"]
        record = history.records[key]
        assert row["record_version"] == record.record_version
        assert row["sources"] == [s.model_dump(mode="json") for s in record.sources]
        assert row["title"] == record.title and row["body"] == record.body
        observed.append((key, row["title"], row["body"]))
    return dict(
        **solve(observed),
        used=pack.budget.used,
        complete=pack.coverage.complete,
        error=pack.error_code,
        linked=len(pack.related_implementations_and_tests),
        navigation=len(pack.navigation),
        stale_references=len(pack.stale_references),
    )


def check_ranking(task, catalog, ranks):
    slots = {}
    for entry in ranks:
        assert entry["task_digest"] == digest(task)
        result = Retrieved.model_validate(entry["result"])
        keys = tuple(entry["keys"])
        assert entry["labels"] == verify_result(result, catalog, keys)
        assert keys not in slots and entry["seconds"] > 0
        slots[keys] = entry
    assert set(slots) == {tuple(allowed(task, group)) for group in (False, True)}
    return slots


def play_task(history, task, folder, catalog, repeat):
    n = task["task"]
    rankings = read(folder / f"query-{n}-{repeat}.json")
    slots = check_ranking(task, catalog, rankings)
    arms = {}
    for arm in "ABCD" if repeat % 2 == 0 else "DCBA":
        query = slots[tuple(allowed(task, arm != "A"))]
        start = monotonic()
        result = (
            raw(query["labels"], history.records)
            if arm == "A"
            else typed(arm, history, task, query)
        )
        arms[arm] = dict(
            **result,
            seconds=monotonic() - start,
            unchanged=sum(k in history.unchanged for k in result["seen"]),
        )
    searches = [
        dict(
            keys=r["keys"],
            labels=r["labels"],
            seconds=r["seconds"],
            dense_hits=r["result"]["dense_hits"],
            bm25_hits=r["result"]["bm25_hits"],
            result_sha256=digest(r["result"]),
        )
        for r in rankings
    ]
    return dict(task=n, repeat=repeat + 1, searches=searches, arms=arms)


def run(folder, base):
    if not __debug__:
        raise RuntimeError("Run with Python assertions enabled")
    identity = read(folder / "identity.json")
    assert identity["pipeline"] == atlas.PIPELINE and identity["upstream"] == atlas.ATLAS_COMMIT
    assert identity["tasks_digest"] == digest(TASKS) and identity["repeats"] == REPEATS
    assert read(folder / "complete.json")["tasks"] == len(TASKS)
    history = History(base, Path(os.environ["CAIRN_ATLAS_ROOT"]))
    rows = []
    catalog = {}
    batches = []
    for task in TASKS:
        history.prepare(task)
        n = task["task"]
        if len(catalog) != len(history.records):
            batch = read(folder / f"index-{n}.json")
            assert all(batch["catalog"][k] == v for k, v in catalog.items())
            assert len(catalog) + batch["documents"] == len(batch["catalog"])
            catalog = batch["catalog"]
            assert set(catalog) == set(history.records)
            for key, source in catalog.items():
                name = source["name"]
                assert name == digest([identity["namespace"], key]) + ".md"
                assert source["sha256"] == sha(markdown(history.records[key]))
                _identity(
                    name,
                    source["sha256"],
                    atlas.PIPELINE,
                    Document.model_validate(source["document"]),
                )
            batches.append(dict(task=n, documents=batch["documents"], seconds=batch["seconds"]))
        for repeat in range(REPEATS):
            row = play_task(history, task, folder, catalog, repeat)
            rows.append(row)
        print(f"Replayed {n:02} with {len(catalog)} visible source spans", flush=True)
    return dict(
        tasks_digest=digest(TASKS),
        pipeline=atlas.PIPELINE,
        budget=BUDGET,
        repeats=REPEATS,
        batches=batches,
        rows=rows,
        archive=history.verify_archive(),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        write(args.output, run(args.run, Path(temp)))
