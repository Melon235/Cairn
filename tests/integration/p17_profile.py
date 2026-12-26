"""Opt-in profile of the frozen importer, limited to aggregate timings."""

import cProfile
import json
import pstats
import time
from pathlib import Path

from cairn.binding import bind
from cairn.dsh_history import publish
from cairn.dsh_recall import Recall, recall
from cairn.service import MemoryService

from .p17_product import checkout

METHODS = {
    "dsh_history": {"publish", "collect", "_log", "_files", "_select"},
    "dsh_exports": {"parse_source", "symbol_groups"},
    "service": {"read", "_publish", "capture", "change_get"},
    "db": {"project", "records"},
    "store": {"read", "publish"},
    "code": {"snapshot", "source_digests", "read_blobs"},
    "git": {"git"},
}


def test_profile_frozen_publish(tmp_path):
    repo = tmp_path / "repo"
    checkout(repo)
    service = MemoryService(bind(tmp_path / "cfg", tmp_path / "data", repo, "cairn", "bench"))
    service.db.migrate()
    for kind in ("cold", "warm"):
        with cProfile.Profile() as sample:
            result = publish(service, "src", "tests", 1800)
        start = time.perf_counter()
        answer = recall(service, Recall(task="Recover change_capture receipt"), repo)
        assert answer["head"] == result["head"] and answer["evidence"]
        data = {
            "files": result["files"],
            "created": result["created"],
            "query_ms": round(1000 * (time.perf_counter() - start)),
        }
        for (path, _, name), (_, n, _, cumulative, _) in pstats.Stats(sample).stats.items():
            component = Path(path).stem
            if name in METHODS.get(component, set()):
                data[f"{component}.{name}"] = [n, round(1000 * cumulative)]
        print("PROFILE", kind, json.dumps(data, sort_keys=True), flush=True)
