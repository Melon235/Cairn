"""Verify receipt closure and read all parent/child digests from the actual local stores."""

import json
import os
import sys
from pathlib import Path

from cairn.binding import load
from cairn.safety import canonical
from cairn.service import MemoryService
from cairn.views import receipts

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dsh_multifile"))
from check_index import check  # noqa: E402


def verify(config):
    service = MemoryService(load(config))
    state = service.read()
    folder = config.parent
    pub = json.loads((folder / "publication.json").read_bytes())
    items = receipts(state.files)
    assert sorted(pub["receipts"]) == sorted(row.receipt_id for row in items)
    accepted = set()
    for row in items:
        found = service.change_get(row.change_id)
        assert found.receipt_id == row.receipt_id and found.durability == "COMMITTED"
        assert found.knowledge_effect == "UPDATED" and found.projection_status == "READY"
        assert found.code_snapshot.fingerprint == state.code.fingerprint
        assert not (accepted.intersection(found.accepted_ids) or found.proposal_ids)
        accepted.update(found.accepted_ids)
    assert accepted == set(state.view.records) and len(accepted) == pub["files"]
    assert service.store.head() == pub["memory_revision"] == state.revision
    print(len(items), "commit receipts independently verified", flush=True)
    check(config)
    sync = json.loads((folder / "synced.json").read_bytes())
    assert service.store.head() == state.revision
    with (folder / "checked_index.json").open("xb") as output:
        output.write(
            canonical(
                {
                    k: sync[k]
                    for k in ("documents", "indexed_memory_revision", "generation", "pipeline")
                }
            )
        )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable verification")
    verify(Path(os.environ["CAIRN_CONFIG"]))
