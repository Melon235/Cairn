"""Chronological offline AtlasRAG collection. Never load the scoring key here."""

import argparse
import json
import os
import time
from pathlib import Path
from uuid import uuid4

from cairn import atlas
from cairn.evidence import Built, Retrieved, _identity
from cairn.git import ancestor, commit
from cairn.safety import atomic_write, canonical, digest, private_dir, scan, sha

from .workload import BY_KEY, REPEATS, ROOT, SPANS, TASKS


def payload(span, upstream):
    title, body, _ = span.extract(upstream)
    data = f"# {title}\n\n{body}\n".encode()
    scan(data)
    return data


def allowed(task, typed):
    """No eligibility labels come from the oracle. Replay checks this against the PG view."""
    n = task["task"]
    seen = [s for s in SPANS if s.start <= n]
    retired = {s.replaces for s in seen}
    return sorted(
        s.key
        for s in seen
        if (not s.modules or set(s.modules).intersection(task["modules"]))
        and (
            not typed
            or (
                s.key not in retired
                and not s.pending
                and (s.kind != "IMPLEMENTATION_FACT" or s.start == n)
            )
        )
    )


def verify_result(result, catalog, keys):
    mapping = {catalog[key]["document"]["document_id"]: key for key in keys}
    assert len(mapping) == len(keys)
    assert result.evidence and result.mode == "HYBRID" and result.ordering == "RERANKER"
    labels = []
    for parent in result.evidence:
        key = mapping[parent.document_id]
        doc = catalog[key]["document"]
        assert parent.revision_id == doc["revision_id"]
        assert sha(parent.content.encode()) == doc["parents"][parent.context_id]
        assert all(
            doc["hits"][i]["context_id"] == parent.context_id
            for i in parent.retrieval_chunk_ids
        )
        labels.append(key)
    return labels


def write(path, obj):
    atomic_write(path, canonical(obj), create=True)


def check_prefix(task, upstream):
    frozen = json.loads((ROOT / "facts.json").read_text())
    expected = {f["key"]: f for f in frozen if f["start"] == task["task"]}
    for span in SPANS:
        if span.start == task["task"]:
            title, body, source = span.extract(upstream)
            spec = expected.pop(span.key)
            assert (spec["source"], spec["span_sha256"], spec["heading"]) == (
                source,
                sha(body.encode()),
                title,
            )
    assert not expected


def index(folder, upstream, task, namespace, catalog):
    n = task["task"]
    spans = [span for span in SPANS if span.start == n]
    if not spans:
        return
    docs = private_dir(folder / f"batch-{n}")
    names = {digest([namespace, s.key]) + ".md": s for s in spans}
    manifest = {}
    for name, span in names.items():
        data = payload(span, upstream)
        atomic_write(docs / name, data, create=True)
        manifest[name] = sha(data)
    start = time.monotonic()
    built = Built.model_validate(
        atlas.invoke(dict(action="build", directory=str(docs), manifest=manifest))
    )
    elapsed = time.monotonic() - start
    assert built.pipeline == atlas.PIPELINE and set(built.documents) == set(names)
    for name, doc in built.documents.items():
        assert sha((docs / name).read_bytes()) == manifest[name]
        _identity(name, manifest[name], built.pipeline, doc)
        catalog[names[name].key] = dict(
            name=name, sha256=manifest[name], document=doc.model_dump(mode="json")
        )
    write(
        folder / f"index-{n}.json", dict(seconds=elapsed, documents=len(names), catalog=catalog)
    )
    print(f"Task {n:02} indexed {len(names)} new source spans in {elapsed:.2f}s", flush=True)


def retrieve(task, keys, catalog):
    docs = {catalog[key]["name"]: catalog[key]["document"] for key in keys}
    manifest = {catalog[key]["name"]: catalog[key]["sha256"] for key in keys}
    start = time.monotonic()
    result = Retrieved.model_validate(
        atlas.invoke(
            dict(action="retrieve", query=task["query"], documents=docs, manifest=manifest)
        )
    )
    elapsed = time.monotonic() - start
    labels = verify_result(result, catalog, keys)
    return dict(
        seconds=elapsed,
        task_digest=digest(task),
        keys=keys,
        labels=labels,
        result=result.model_dump(mode="json"),
    )


def collect(folder: Path):
    if not __debug__:
        raise RuntimeError("Run with Python assertions enabled")
    if folder.exists():
        raise FileExistsError("Use a new empty run path")
    upstream = Path(os.environ["CAIRN_ATLAS_ROOT"])
    assert commit(upstream) == atlas.ATLAS_COMMIT
    # Each invocation gets an empty physical collection. Insert new slices in
    # chronological order, so global BM25 corpus statistics see no future text.
    private_dir(folder)
    namespace = uuid4().hex
    os.environ["CAIRN_MILVUS_COLLECTION"] = "cairn_pilot_" + namespace
    atlas.backend()
    write(
        folder / "identity.json",
        dict(
            pipeline=atlas.PIPELINE,
            upstream=atlas.ATLAS_COMMIT,
            tasks_digest=digest(TASKS),
            repeats=REPEATS,
            namespace=namespace,
        ),
    )
    catalog = {}
    previous = None
    for task in TASKS:
        n = task["task"]
        if previous:
            ancestor(upstream, previous, task["before"])
        previous = task["before"]
        check_prefix(task, upstream)
        index(folder, upstream, task, namespace, catalog)
        assert set(catalog) == {key for key, s in BY_KEY.items() if s.start <= n}
        for repeat in range(REPEATS):
            ranks = {}
            for typed in (False, True) if not repeat % 2 else (True, False):
                keys = tuple(allowed(task, typed))
                if keys not in ranks:
                    ranks[keys] = retrieve(task, list(keys), catalog)
            write(folder / f"query-{n}-{repeat}.json", list(ranks.values()))
            print(
                f"Task {n:02} repeat {repeat + 1}, {len(ranks)} distinct scopes, "
                f"{sum(r['seconds'] for r in ranks.values()):.2f}s",
                flush=True,
            )
    write(folder / "complete.json", dict(tasks=len(TASKS), spans=len(catalog), repeats=REPEATS))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    collect(parser.parse_args().run.absolute())
