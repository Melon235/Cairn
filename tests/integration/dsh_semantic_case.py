"""Offline controls for semantic retrieval independent of the two Django questions."""

import json

from conftest import vcs

from cairn.dsh_faults import prepare
from cairn.dsh_history import publish
from cairn.dsh_recall import Recall, recall
from cairn.evidence import sync

from .dsh_support import refund

# No project names or source identifiers in the Chinese probes. Keep the
# positive, unrelated question and nonexistent exact path together.
QUERIES = {
    "translation": "申请退款九元，可用额度只有四元。如何避免超额退款？",
    "unrelated": "怎样计算小行星绕太阳运行的公转周期？",
    "missing_path": "pkg/not_present.py",
}


def test_dsh_semantic_controls(service, repo):
    review = refund(repo)
    (repo / "pkg/notifications.py").write_text("def subscribe(address):\n    return address\n")
    (repo / "pkg/stock.py").write_text("def reserve(product, quantity):\n    return quantity\n")
    vcs(repo, "add", "pkg")
    vcs(repo, "commit", "-qm", "Record stock reservations and notification preferences")
    publish(service, "pkg", "tests", 3)
    receipt = service.capture(prepare(service, review))
    lesson = receipt.accepted_ids[0]
    info = sync(service)
    assert info["documents"] >= 4
    rows = {}
    for label, question in QUERIES.items():
        request = Recall(task=question, details=True)
        lexical = recall(service, request, repo, retrieval="lexical", host_json=True)
        assert not lexical["memory"]["evidence"]
        hybrid = recall(service, request, repo, retrieval="atlas-required", host_json=True)
        stats = hybrid["retrieval"]
        assert stats["dense_hits"] and stats["scored"] and not stats["reasons"]
        visible = hybrid["memory"]["evidence"]
        rows[label] = dict(
            lexical=0,
            hybrid=len(visible),
            correct_lesson=any(e["id"] == lesson for e in visible),
            selected=[e["title"] for e in visible],
            dense_hits=stats["dense_hits"],
            bm25_hits=stats["bm25_hits"],
            scored=stats["scored"],
        )
    print("SEMANTIC_CONTROLS", json.dumps(rows, sort_keys=True))
    assert not rows["unrelated"]["hybrid"] and not rows["missing_path"]["hybrid"]
    assert rows["translation"]["correct_lesson"] and rows["translation"]["hybrid"] == 1


def test_large_constant_delivery_in_all_three_modes(service, repo):
    code = repo / "warehouse"
    code.mkdir()
    (code / "policy.py").write_text(
        "# " + "x" * (450 * 1024) + "\n"
        "PARCEL_RETRY_WINDOW: int = 78901\n"
        "raise RuntimeError('must not run')\n"
    )
    vcs(repo, "add", "warehouse")
    vcs(repo, "commit", "-qm", "Warehouse policy")
    (code / "rates.py").write_text("def dispatch(): pass\n")
    vcs(repo, "add", "warehouse")
    vcs(repo, "commit", "-qm", "Independent rate work")
    imported = publish(service, "warehouse", "tests", 1)
    assert imported["large_files"] == imported["constant_entries"] == 1
    assert imported["symbol_only_files"] == 1
    assert sync(service)["documents"] == 2
    request = Recall(task="Find PARCEL_RETRY_WINDOW", details=True, entry_limit=1)
    versions = set()
    for mode, ordering in [
        ("lexical", "NONE"),
        ("vector", "DENSE"),
        ("atlas-required", "RERANKER"),
    ]:
        result = recall(service, request, repo, retrieval=mode, host_json=True)
        status = result["retrieval"]
        assert status["ordering"] == ordering and not status["reasons"]
        assert status["lexical_protection"] == [{"reason": "SYMBOL", "position": 1}]
        (note,) = result["memory"]["evidence"]
        versions.add(note["version"])
        (entry,) = result["display"]["evidence"]
        assert entry["title"] == "warehouse/policy.py"
        assert entry["text"] == "PARCEL_RETRY_WINDOW:2 [constant]"
        if mode != "lexical":
            assert "atlas_rank" in note and status["admitted"] == 1
        print("LARGE_CONSTANT", mode, ordering, status["dense_hits"], status["scored"])
    assert len(versions) == 1
