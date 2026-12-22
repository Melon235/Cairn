"""Independently read a fully built project generation from both dedicated stores."""

import json
import os
from pathlib import Path

from cairn import atlas
from cairn.binding import load
from cairn.evidence import Built, _physical, publication
from cairn.index_view import index_view
from cairn.service import MemoryService


def check(config):
    service = MemoryService(load(config))
    assert service.bound.repo == Path.cwd()
    state = service.read()
    name = service.bound.project_id
    folder = config.parent
    result = json.loads((folder / "synced.json").read_bytes())
    assert (
        json.loads((folder / "facts.json").read_bytes())["snapshot"] == state.code.fingerprint
    )
    receipt = json.loads((folder / "publication.json").read_bytes())
    assert receipt["memory_revision"] == state.revision
    with service.db.connection() as conn:
        current = publication(service.db, conn)
    assert (
        current.backend == atlas.backend()
        and current.pipeline == atlas.PIPELINE == result["pipeline"]
    )
    assert current.revision == state.revision == result["indexed_memory_revision"]
    assert current.generation == result["generation"]
    assert current.view_hash == index_view(service.bound, state).fingerprint
    print(name, "identity acknowledged", flush=True)
    reuse = {_physical(current.namespace, k, e): e.sha256 for k, e in current.entries.items()}
    assert len(reuse) == len(current.entries) == result["documents"] == receipt["files"]
    # An empty change manifest enters only the verifier of the pinned worker.
    checked = Built.model_validate(
        atlas.invoke(dict(action="build", manifest={}, reuse=reuse, directory=None))
    )
    assert checked.pipeline == current.pipeline and set(checked.documents) == set(reuse)
    for key, entry in current.entries.items():
        assert entry.document == checked.documents[_physical(current.namespace, key, entry)]
    print(
        name,
        "untouched generation",
        current.generation,
        "verified",
        len(reuse),
        "documents",
        flush=True,
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions")
    check(Path(os.environ["CAIRN_CONFIG"]))
