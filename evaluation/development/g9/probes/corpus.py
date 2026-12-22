"""Additional public snapshot cases. Do not infer a verified negative partition."""

import json

import pytest
from benchmarks.contracts.models import SnapshotManifest
from benchmarks.datasets.open_ragbench import OpenRagBenchAdapter
from benchmarks.snapshots.manifest import build_manifest, write_manifest


def fixture(root, *, mismatch=False):
    ids = ("doc-9", "doc-4", "doc-10", "doc-8", "doc-7", "doc-16")
    data = {
        "queries.json": {
            q: {
                "query": "text?",
                "type": "extractive",
                "source": "text-image" if q == "second" else "text",
            }
            for q in ["first", "second", "third"]
        },
        "qrels.json": {
            q: {"doc_id": d, "section_id": 2}
            for q, d in zip(["first", "second", "third"], [ids[0], ids[1], ids[0]], strict=True)
        },
        "answers.json": dict(first="x", second="y", third="z"),
        "pdf_urls.json": {d: f"https://example.test/document/{d}" for d in ids},
    }
    for name, contents in data.items():
        (root / name).write_text(json.dumps(contents))
    args = dict(
        dataset_revision="small",
        license="local",
        source_url="local",
        relative_files=tuple(data),
        total_documents=len(ids),
        total_queries=3,
        supported_queries=2,
    )
    try:
        manifest = build_manifest(
            root, corpus_document_ids=ids[:-1] + ("different",) if mismatch else ids, **args
        )
    except TypeError as exc:
        # Exercise the historical report even if the old builder has only counts.
        if "unexpected keyword argument 'corpus_document_ids'" not in str(exc):
            raise
        manifest = build_manifest(root, **args)
    write_manifest(root, manifest)
    return manifest, ids


def test_counts_on_second_corpus(tmp_path):
    manifest, ids = fixture(tmp_path)
    profiles = OpenRagBenchAdapter(tmp_path).supported_profiles()
    full = profiles["FULL_CORPUS"]
    assert (full["documents"], full["queries"]) == (6, 2)
    assert full["qrel_referenced_documents"] == 2 and full["unreferenced_documents"] == 4
    assert full["verified_hard_negative_documents"] is None
    assert profiles["NEGATIVE_ONLY_CORPUS"]["status"] == "BLOCKED_UNVERIFIED_PARTITION"
    restored = SnapshotManifest.model_validate_json(manifest.model_dump_json())
    assert isinstance(restored.corpus_document_ids, tuple)
    assert set(restored.corpus_document_ids) == set(ids)


def test_missing_pdf_manifest_entry(tmp_path):
    fixture(tmp_path)
    path = tmp_path / "manifest.json"
    data = json.loads(path.read_text())
    data["files"] = [f for f in data["files"] if f["relative_path"] != "pdf_urls.json"]
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        OpenRagBenchAdapter(tmp_path)


def test_different_ids_with_the_same_count_are_rejected(tmp_path):
    with pytest.raises(ValueError):
        fixture(tmp_path, mismatch=True)
        OpenRagBenchAdapter(tmp_path)
