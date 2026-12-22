"""Exercise an actual publication and version-bound detail from a duplicate-only hit."""

import pytest
from conftest import vcs

from cairn.dsh_detail import DetailRequest, read_detail
from cairn.dsh_history import publish
from cairn.dsh_recall import Recall, recall
from cairn.errors import CairnError
from cairn.safety import canonical


def test_visible_shared_change_has_its_own_detail_address(service, repo):
    (repo / "dispatch").mkdir()
    for name in ("invoice", "ticket", "label"):
        (repo / "dispatch" / f"{name}.py").write_text(f"def render_{name}(): pass\n")
    vcs(repo, "add", "dispatch")
    vcs(repo, "commit", "-qm", "Preserve parcel routing preferences")
    head = vcs(repo, "rev-parse", "HEAD")
    receipt = publish(service, "dispatch", "tests", 1)
    assert receipt["created"] == 3
    result = recall(service, Recall(task="parcel routing", details=True), repo, host_json=True)
    displayed = result["display"]
    assert displayed["partial"] and len(displayed["evidence"]) == 3
    assert canonical(displayed).count(head[:12].encode()) == 1
    memory = result["memory"]
    second = memory["evidence"][1]
    assert second["locator_only"] and second["shared_with"] == "E1"
    address = DetailRequest(
        revision=memory["revision"],
        snapshot=memory["snapshot"],
        id=second["id"],
        version=second["version"],
    )
    detail = read_detail(service, address, repo)
    assert second["text"] in detail["text"] and head in detail["text"]
    assert detail["version"] == second["version"]
    assert not detail["authority"]
    (repo / second["title"]).write_text("# unrelated content\n")
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        read_detail(service, address, repo)
