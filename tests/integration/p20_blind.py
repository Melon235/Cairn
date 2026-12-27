"""Single blind subject. Never receive labels, the source archive or a test patch."""

import json
import sys
from pathlib import Path

import cairn
from cairn.binding import load
from cairn.dsh_recall import Recall
from cairn.errors import CairnError
from cairn.first_contact import Pins, search
from cairn.first_contact.bridge import Profile, Turn, stage
from cairn.git import commit as head
from cairn.git import git
from cairn.guided import search as previous
from cairn.safety import canonical, scan, sha
from cairn.service import MemoryService
from cloud.codex.p20.blind.packet import check, encode
from integrations.dsh.first_contact.build import prepare
from tests.integration.p18_flow import bind, commit, create, index, line


def evidence(view, tree):
    items = [item for item in view["evidence"] if item["kind"] == "IMPLEMENTATION_FACT"]
    assert len(items) <= 8 and all(item["title"] in tree for item in items)
    assert len({i["title"] for i in items}) == len(items)
    assert not view["rules"] and not view["wiki"] and len(canonical(view)) <= 3672
    return {
        "view": sha(canonical(view)),
        "size": len(canonical(view)),
        "candidates": [[sha(i["title"].encode()), len(canonical(i))] for i in items],
    }


def delivered(message):
    markers = [
        b["text"]
        for m in message["messages"]
        if m["role"] == "user" and isinstance(m["content"], list)
        for b in m["content"]
        if b["type"] == "text" and line.MARKER in b["text"]
    ]
    if not markers:
        return None
    (text,) = markers
    assert len(text.encode()) <= 4096
    (result,) = [json.loads(row) for row in text.splitlines() if row.startswith("{")]
    return result


def client(home, repo, cfg, request, pins, answer, data, *, reports=False):
    home.mkdir(mode=0o700)
    dsh, env = line.settings(home, cfg)
    profile = Profile(
        turn=Turn(batch="blind", line="fresh", arm="G", step=1),
        pins=pins,
        request_sha256=sha(canonical(request)),
        config_sha256=sha(cfg.read_bytes()),
        reports=reports,
    )
    plugin = home / "plugin"
    prepare(plugin)
    runtime = (plugin, stage(home / "host", repo, profile))
    trace = home / "trace"
    trace.mkdir(mode=0o700)
    flags = ["--assessment", "off", "--trace-dir", trace]
    view = answer["display"]
    displayed = bool(
        view["evidence"]
        or view.get("entries")
        or view.get("more")
        or view["partial"]
        or view.get("degraded")
    )
    calls = []

    def choose(msg):
        data["arrivals"] += 1
        observed = delivered(msg)
        assert observed == (view if displayed else None)
        if not calls and view["evidence"]:
            calls.append(1)
            return [("cairn_read", dict(ref="E1"))], ""
        if calls:
            part = line.response(msg, 1)["content"]
            result = json.loads(part if isinstance(part, str) else part[0]["text"])
            assert (
                result["authority"] is False
                and result["version"] == answer["memory"]["evidence"][0]["version"]
            )
        return [], "END"

    with line.local_messages(home, env, choose, limit=2) as received:
        out = line.run_flash(
            home, repo, env, dsh, flags, request.task.encode(), runtime=runtime
        )
    assert (
        out.returncode == 0 and out.stdout.strip() == b"END" and len(received) == 1 + len(calls)
    )
    (log,) = trace.glob("cairn-*.jsonl")
    assert log.is_file() and not log.stat().st_mode & 0o077
    events = [json.loads(s) for s in log.read_bytes().splitlines()]
    assert all(r["seq"] == i and r["schema"] == 1 for i, r in enumerate(events, 1))
    first = events[0]
    assert (
        first["event"] == "recall"
        and first["revision"] == pins.revision
        and first["head"] == pins.head
    )
    assert first["ranking"] == view["ranking"] and not first["degraded"]
    assert first["retrieval"]["display_sha256"] == sha(canonical(view))
    assert first["retrieval"]["decision"] == answer["retrieval"]["decision"]
    assert (
        events[-1]["event"] == "end"
        and events[-1]["terminal"] == "completed"
        and events[-1]["complete"]
    )
    requests = [r for r in events if r["event"] == "request"]
    assert len(requests) == len(received) and all(
        r["request"] == i and r["included"] is displayed for i, r in enumerate(requests, 1)
    )
    assert data["arrivals"] == len(received)


def test_subject(tmp_path):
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
    record, tree = check(Path("/case"))
    repo, cfg = tmp_path / "work", tmp_path / "binding"
    data = {"input": sha(encode(record)), "status": "OK", "arrivals": 0}
    at = "QUESTION"
    try:
        request = Recall(task=record["task"], details=True, max_bytes=3672)
        scan(canonical(request))
        at = "INDEX"
        create(repo, tree)
        bind(tmp_path, repo, cfg, "fresh")
        commit(repo, "Bind current historical module")
        assert git(repo, "rev-list", "--count", "--all").strip() == b"2"
        revision = index(repo, cfg, "django")["memory_revision"]
        service = MemoryService(load(cfg))
        pins = Pins(project="fresh", workspace="p17", head=head(repo), revision=revision)
        at = "GUIDED"
        old = previous(service, request, repo)
        data["guided"] = evidence(old["display"], tree)
        at = "HANDOFF"
        current = search(service, request, repo, pins=pins)
        data["handoff"] = evidence(current["display"], tree)
        data["route"] = current["retrieval"]["decision"]
        at = "CLIENT"
        client(tmp_path / "browser", repo, cfg, request, pins, current, data)
        at = "SNAPSHOT"
        assert head(repo) == pins.head and service.store.head() == revision
        assert not git(repo, "status", "--porcelain")
        assert all((repo / path).read_bytes() == body for path, body in tree.items())
    except CairnError as exc:
        data["status"] = "BLOCKED" if exc.code == "SECRET_DETECTED" else at
    except Exception:
        data["status"] = at
    print("OBSERVATION", encode(data).decode(), flush=True)
