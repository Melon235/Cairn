import pytest

from cairn.errors import CairnError

from .support import request


def test_noop_replay_conflict(service):
    req = request(service, noop_reason="Formatting only")
    a = service.capture(req)
    b = service.capture(req)
    assert a == b
    assert a.knowledge_effect == "NO_KNOWLEDGE_CHANGE"
    assert a.memory_revision == service.bound.store.head()
    assert service.change_get(req.idempotency_key) == a
    with pytest.raises(CairnError, match="IDEMPOTENCY_KEY_REUSED"):
        service.capture(req.model_copy(update={"summary": "Different"}))
