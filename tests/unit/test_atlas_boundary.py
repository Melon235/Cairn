import pytest

from cairn import atlas, atlas_worker
from cairn.context import ContextRequest
from cairn.errors import CairnError


def configure(monkeypatch):
    monkeypatch.setenv("CAIRN_ATLAS_ROOT", "/opt/atlas")
    monkeypatch.setenv("CAIRN_ATLAS_PYTHON", "/opt/atlas/env/bin/python")
    monkeypatch.setenv("CAIRN_ATLAS_DSN", "postgresql://test@127.0.0.1:5432/cairn_atlas_demo")
    monkeypatch.setenv("CAIRN_MILVUS_URI", "http://127.0.0.1:19530")
    monkeypatch.setenv("CAIRN_MILVUS_COLLECTION", "cairn_demo")


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CAIRN_ATLAS_DSN", "postgresql://test@127.0.0.1/atlasrag"),
        ("CAIRN_ATLAS_DSN", "postgresql://test@127.0.0.1/cairn_atlas_ok?host=example.invalid"),
        ("CAIRN_ATLAS_DSN", "postgresql://test@example.invalid/cairn_atlas_ok"),
        ("CAIRN_MILVUS_URI", "http://127.0.0.1:80@example.invalid:19530"),
        ("CAIRN_MILVUS_URI", "http://example.invalid:19530"),
        ("CAIRN_MILVUS_COLLECTION", "atlasrag"),
    ],
)
def test_only_local_dedicated_backend(monkeypatch, name, value):
    configure(monkeypatch)
    assert len(atlas.backend()) == 64
    monkeypatch.setenv(name, value)
    with pytest.raises(CairnError, match="INDEX_UNAVAILABLE"):
        atlas.backend()


def test_no_remote_socket_or_agent_scope_override():
    atlas_worker._offline("socket.connect", (None, ("127.0.0.1", 1234)))
    with pytest.raises(ValueError):
        atlas_worker._offline("socket.connect", (None, ("example.invalid", 443)))
    for key in ("document_ids", "filters", "index_revision", "workspace_id", "web_fallback"):
        with pytest.raises(ValueError):
            ContextRequest(task="lookup", phase="plan", **{key: "everything"})
