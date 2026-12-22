"""The faster dsh reader must still prove both ends of a retrieval."""

import pytest

from cairn.dsh_recall import Recall, recall
from cairn.dsh_search import LocalHistory
from cairn.errors import CairnError

from .support import approve, create


def test_two_fresh_service_reads_and_rejected_edit_after_search(service, repo, monkeypatch):
    reads = []
    original = service.read

    def observed():
        state = original()
        reads.append(state.revision)
        return state

    monkeypatch.setattr(service, "read", observed)
    packet = recall(service, Recall(task="warehouse"), repo)
    assert reads == [packet["revision"]] * 2

    retrieve = LocalHistory.retrieve

    def edit(self, query, scope):
        result = retrieve(self, query, scope)
        (repo / "pending.py").write_text("# concurrent change\n")
        return result

    monkeypatch.setattr(LocalHistory, "retrieve", edit)
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        recall(service, Recall(task="warehouse"), repo)


def test_unresolved_rule_stops_before_search_and_binding_checked(service, repo, monkeypatch):
    approve(service, service.capture(create(service, scope={"concepts": ["routing"]})))

    def forbidden(*args):
        pytest.fail("search ran before the mandatory scope was resolved")

    monkeypatch.setattr(LocalHistory, "retrieve", forbidden)
    with pytest.raises(CairnError, match="MEMORY_NOT_READY"):
        recall(service, Recall(task="warehouse"), repo)
    (repo / ".cairn/project.yaml").write_text("other")
    with pytest.raises(CairnError, match="PROJECT_NOT_BOUND"):
        recall(service, Recall(task="warehouse"), repo)
