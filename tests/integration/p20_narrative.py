"""Use a fresh installation to compare guided, strict handoff and the optional reader."""

import json
import sys
from pathlib import Path

import cairn
from cairn.binding import load
from cairn.dsh_recall import Recall
from cairn.errors import CairnError
from cairn.first_contact import Pins, search
from cairn.git import commit as head
from cairn.git import git
from cairn.guided import search as previous
from cairn.safety import canonical, scan, sha
from cairn.service import MemoryService
from cloud.codex.p20 import confirm
from cloud.codex.p20.blind import packet
from cloud.codex.p20.follow import materials
from tests.integration.p18_flow import bind, commit, create, index
from tests.integration.p20_blind import client, evidence


def test_read(tmp_path):
    assert Path(cairn.__file__).resolve().is_relative_to(sys.prefix)
    assert not any(
        Path(p).exists()
        for p in (
            "/input",
            "/extra",
            "/blind",
            "/results",
            "/judge",
            "/workspace/cairn-progress",
            "/run/docker.sock",
        )
    )
    root = Path("/case")
    if "project" in json.loads((root / "request.json").read_bytes()):
        record, tree = materials.check(root)
        folder = confirm.ROOTS[record["project"]].split("/")[0]
    else:
        record, tree = packet.check(root)
        folder = "django"
    repo, cfg = tmp_path / "work", tmp_path / "binding"
    data = {"input": sha(packet.encode(record)), "status": "OK", "arrivals": 0}
    at = "QUESTION"
    try:
        req = Recall(task=record["task"], details=True, max_bytes=3672)
        scan(canonical(req))
        at = "INDEX"
        create(repo, tree)
        bind(tmp_path, repo, cfg, "fresh")
        commit(repo, "Bind current historical module")
        assert git(repo, "rev-list", "--count", "--all").strip() == b"2"
        rev = index(repo, cfg, folder)["memory_revision"]
        service = MemoryService(load(cfg))
        pins = Pins(project="fresh", workspace="p17", head=head(repo), revision=rev)
        at = "GUIDED"
        data["guided"] = evidence(previous(service, req, repo)["display"], tree)
        at = "HANDOFF"
        strict = search(service, req, repo, pins=pins)
        data["handoff"] = evidence(strict["display"], tree)
        data["before"] = strict["retrieval"]["decision"]
        at = "REPORT"
        actual = search(service, req, repo, pins=pins, reports=True)
        data["report"] = evidence(actual["display"], tree)
        data["route"] = actual["retrieval"]["decision"]
        for name in ("rules", "wiki", "minimum"):
            assert actual["display"].get(name) == strict["display"].get(name)
        at = "CLIENT"
        client(tmp_path / "browser", repo, cfg, req, pins, actual, data, reports=True)
        at = "SNAPSHOT"
        assert head(repo) == pins.head and service.store.head() == rev
        assert not git(repo, "status", "--porcelain")
        assert all((repo / name).read_bytes() == raw for name, raw in tree.items())
    except CairnError as exc:
        data["status"] = "BLOCKED" if exc.code == "SECRET_DETECTED" else at
    except Exception:
        data["status"] = at
    print("OBSERVATION", packet.encode(data).decode(), flush=True)
