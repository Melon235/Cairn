import asyncio
from types import SimpleNamespace

import pytest

from cairn import atlas, atlas_worker
from cairn.context import ContextRequest
from cairn.errors import CairnError
from cairn.safety import canonical, sha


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


def test_projection_checks_sparse_text_metadata_and_exact_row_set():
    payload = dict(
        document_id="doc",
        revision_id="rev",
        chunk_id="child",
        parent_id="parent",
        content="保留原批次",
        sparse_text="批次",
        file_name="batch.md",
        structured_metadata={"page": 1},
    )
    expected = {"child": canonical(payload).decode()}

    class Row(SimpleNamespace):
        def model_dump(self, *, mode):
            assert mode == "json"
            return vars(self)

    def inspect(*rows):
        class Projection:
            closed = False

            async def iter_revision_projection(self, did, rid):
                assert (did, rid) == ("doc", "rev")
                try:
                    for row in rows:
                        yield Row(**row)
                finally:
                    self.closed = True

        index = Projection()
        try:
            return asyncio.run(atlas_worker._verified_hits(index, "doc", "rev", expected))
        finally:
            assert index.closed

    assert inspect(payload) == {
        "child": {"context_id": "parent", "sha256": sha(payload["content"].encode())}
    }
    for rows in (
        [],
        [payload, payload],
        [dict(payload, chunk_id="unexpected")],
        [dict(payload, parent_id="other")],
        [dict(payload, sparse_text="不同")],
        [dict(payload, structured_metadata={"page": True})],
        [dict(payload, file_name="other.md")],
        [dict(payload, revision_id="other")],
    ):
        with pytest.raises(ValueError, match="could not be verified"):
            inspect(*rows)
