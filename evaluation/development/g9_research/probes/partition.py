"""Research probe for an offline four-file snapshot. Use each version's manifest schema."""

import json

import pytest
from benchmarks.contracts.models import SnapshotManifest
from benchmarks.datasets.open_ragbench import DatasetAdapterError, OpenRagBenchAdapter
from benchmarks.snapshots.manifest import build_manifest, write_manifest


def snapshot(root, *, invalid=False):
    corpus = {name: f"https://example.test/{name}" for name in ("a", "b", "c", "d")}
    files = {
        "queries.json": {
            q: {"query": "a question", "type": "extractive", "source": "text"}
            for q in ("one", "two")
        },
        "answers.json": {"one": "x", "two": "y"},
        "qrels.json": {
            "one": {"doc_id": "a", "section_id": 1},
            "other" if invalid else "two": {"doc_id": "a", "section_id": 2},
        },
        "pdf_urls.json": corpus,
    }
    for name, obj in files.items():
        (root / name).write_text(json.dumps(obj))
    # The public builder gained an optional field. Avoid penalizing the old fixture
    # for a parameter it never had. Both adapters see identical files and counts.
    options = {}
    if "corpus_document_ids" in SnapshotManifest.model_fields:
        options["corpus_document_ids"] = tuple(corpus)
    manifest = build_manifest(
        root,
        dataset_revision="local",
        license="fixture",
        source_url="fixture",
        relative_files=tuple(files),
        total_documents=4,
        total_queries=2,
        supported_queries=2,
        **options,
    )
    write_manifest(root, manifest)
    return OpenRagBenchAdapter(root)


def test_advertised_negative_only_requires_evidence(tmp_path):
    profile = snapshot(tmp_path).supported_profiles()
    assert profile["NEGATIVE_ONLY_CORPUS"].get("status") == "BLOCKED_UNVERIFIED_PARTITION"
    assert profile["FULL_CORPUS"]["verified_hard_negative_documents"] is None


def test_counts_unique_referenced_documents(tmp_path):
    counts = snapshot(tmp_path).supported_profiles()["FULL_CORPUS"]
    assert counts.get("qrel_referenced_documents") == 1
    assert counts["unreferenced_documents"] == 3


def test_stable_full_corpus_counts(tmp_path):
    counts = snapshot(tmp_path).supported_profiles()["FULL_CORPUS"]
    assert (counts["documents"], counts["queries"]) == (4, 2)


def test_reject_bad_qrel_mapping(tmp_path):
    with pytest.raises(DatasetAdapterError):
        snapshot(tmp_path, invalid=True)
