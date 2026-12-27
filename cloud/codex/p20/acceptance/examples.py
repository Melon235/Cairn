"""Long reports through the installed G and B clients. These examples are public."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

import cairn
from cairn.binding import load
from cairn.dsh_recall import Recall
from cairn.first_contact import Pins, search
from cairn.first_contact.bridge import Profile, Turn, stage
from cairn.git import commit as head
from cairn.safety import canonical, sha
from cairn.service import MemoryService
from cloud.codex.p18.questions import LIMIT
from integrations.dsh.first_contact.build import prepare
from tests.integration.p20_client import (
    assistance,
    bind,
    commit,
    create,
    index,
    line,
    result_text,
    visible,
)

ISSUE = (
    "Invoice totals omit a row after the table is filtered.\nThe example sets debug_flag=True."
)
PATH = "app/invoices.py"
NEW = "def invoice_totals():\n    return 11\n"
CHECK = (
    b"from pathlib import Path\nimport runpy\n\n"
    b"def test_entry():\n"
    b"    assert runpy.run_path(str(Path('app/invoices.py')))['invoice_totals']() == 11\n"
)


def audit(home, profile, answer, received, shown):
    pins, arm = profile.pins, profile.turn.arm
    (log,) = (home / "trace").glob("cairn-*.jsonl")
    assert log.resolve() == log and log.stat().st_nlink == 1 and not log.stat().st_mode & 0o077
    events = [json.loads(row) for row in log.read_bytes().splitlines()]
    assert all(r["seq"] == i and r["schema"] == 1 for i, r in enumerate(events, 1))
    (first,) = [r for r in events if r["event"] == "recall"]
    assert (
        events[0] == first and first["head"] == pins.head and first["revision"] == pins.revision
    )
    assert first["ranking"] == "LOCAL_HANDOFF" and not first["degraded"]
    assert first["minimum"] == ({"M1": "NOT_RUN"} if arm == "B" else {})
    meta = first["retrieval"]
    assert meta["requested"] == "handoff" and meta["ordering"] == "NONE" and not meta["parents"]
    assert meta["decision"] == answer["retrieval"]["decision"]
    assert meta["display_sha256"] == sha(canonical(answer["display"]))
    if shown:
        assert first["bytes"] == len(canonical(shown)) <= LIMIT[arm]
    else:
        assert arm == "G" and not first["items"] and not first["partial"]
    requests = [r for r in events if r["event"] == "request"]
    assert len(requests) == len(received)
    for i, (r, msg) in enumerate(zip(requests, received, strict=True), 1):
        assert r["request"] == i and r["included"] is (shown is not None)
        assert visible(msg) == shown
    (last,) = [r for r in events if r["event"] == "end"]
    assert last == events[-1] and last["terminal"] == "completed" and last["complete"] is True


@pytest.mark.parametrize("arm", ["G", "B"])
@pytest.mark.parametrize("mode", ["example", "lookup", "later", "tamper", "installed", "stale"])
def test_message(tmp_path, arm, mode):
    assert Path(cairn.__file__).resolve().is_relative_to(sys.prefix)
    assert not any(
        Path(p).exists()
        for p in (
            "/input",
            "/case",
            "/judge",
            "/blind",
            "/run/docker.sock",
            "/workspace/cairn-progress",
        )
    )
    repo, cfg, home = tmp_path / "work", tmp_path / "binding", tmp_path / "new-session"
    old = b"def invoice_totals(): return 10\n"
    create(
        repo, {PATH: old, "app/other.py": b"def preserve_star(): return 0\n", line.TEST: CHECK}
    )
    bind(tmp_path, repo, cfg, "contact")
    commit(repo, "Bound application")
    rev = index(repo, cfg, "app")["memory_revision"]
    pins = Pins(project="contact", workspace="p17", head=head(repo), revision=rev)
    home.mkdir(mode=0o700)
    dsh, env = line.settings(home, cfg)
    if arm == "G":
        (home / "trace").mkdir(mode=0o700)
        flags = ["--assessment", "off", "--trace-dir", home / "trace"]
    else:
        flags = assistance(home, env, "contact", PATH, "invoice_totals", CHECK)
    task = "find debug_flag\n" + ISSUE if mode == "lookup" else ISSUE
    req = Recall(
        task=task,
        details=True,
        max_bytes=LIMIT[arm],
        minimum=[line.target_for(CHECK)] if arm == "B" else [],
    )
    turn = Turn(batch="examples", line="invoices", arm=arm, step=2 if mode == "later" else 1)
    profile = Profile(
        turn=turn,
        pins=pins,
        request_sha256=sha(canonical(req)),
        config_sha256=sha(cfg.read_bytes()),
        policy_sha256=sha((home / "policy.json").read_bytes()) if arm == "B" else None,
        reports=True,
    )
    profile.matches(req)
    client = home / "client"
    prepare(client)
    runtime = client, stage(home / "host", repo, profile)

    def send(choose, limit):
        with line.local_messages(home, env, choose, limit=limit) as got:
            out = line.run_flash(home, repo, env, dsh, flags, task.encode(), runtime=runtime)
        return out, got

    if mode in {"tamper", "installed"}:
        path = home / "host/profile.json"
        folder = home / "runtime/profiles/cairn"

        def flip(hook=None):
            if hook is not None:
                assert hook == folder / "cordis.patch.yml" and hook.is_file()
            assert path.read_bytes() == canonical(profile)
            path.chmod(0o600)
            path.write_bytes(canonical(profile.model_copy(update={"reports": False})))
            path.chmod(0o400)

        if mode == "tamper":
            flip()
        with line.local_messages(home, env, lambda _: ([], "UNEXPECTED"), limit=1) as got:
            if mode == "tamper" and arm == "B":
                # B validates the trusted profile even before installing the client.
                with pytest.raises(subprocess.CalledProcessError) as refused:
                    line.run_flash(home, repo, env, dsh, flags, task.encode(), runtime=runtime)
                error = refused.value
                assert error.returncode == 1 and error.cmd[1] == client / "install.mjs"
                assert b"Error: RUN_NOT_ALLOWED" in error.stderr and not folder.exists()
            else:
                out = line.run_flash(
                    home,
                    repo,
                    env,
                    dsh,
                    flags,
                    task.encode(),
                    runtime=runtime,
                    patch=flip if mode == "installed" else None,
                )
                assert folder.is_dir() and out.returncode != 0
                assert b"Cairn recall unavailable" in out.stdout + out.stderr
        assert not got and path.read_bytes() != canonical(profile)
        print("MESSAGE", mode, arm, len(got), "REJECTED", flush=True)
        return

    service = MemoryService(load(cfg))
    answer = search(service, req, repo, pins=pins, reports=turn.step == 1)
    hit = mode in {"example", "stale"}
    assert answer["retrieval"]["decision"] == ("REPORT" if hit else "ABSENT")
    view = answer["display"]
    assert [item["title"] for item in view["evidence"]] == ([PATH] if hit else [])
    if arm == "B":
        (item,) = view["minimum"]
        assert item["status"] == "NOT_RUN" and item["action"] == "RUN"
    else:
        assert "minimum" not in view
    shown = view if hit or arm == "B" else None
    steps = []
    refs = []

    def choose(msg):
        assert visible(msg) == shown
        tools = {t["name"] for t in msg["tools"]}
        assert "cairn_read" in tools and ("cairn_verify" in tools) == (arm == "B")
        if not hit:
            return [], "DONE"
        if not steps:
            if mode == "stale":
                (repo / PATH).write_bytes(NEW.encode())
            steps.append("detail")
            return [("cairn_read", {"ref": "E1"})], ""
        if mode == "stale":
            (part,) = [
                block
                for message in msg["messages"]
                if isinstance(message["content"], list)
                for block in message["content"]
                if block["type"] == "tool_result"
            ]
            assert part.get("is_error") and "untrusted_evidence" not in str(part)
            return [], "DENIED"
        result = line.response(msg, len(steps))
        if steps[-1] == "detail":
            detail = json.loads(result_text(result))
            assert detail["authority"] is False and detail["trust"] == "untrusted_evidence"
            assert detail["version"] == answer["memory"]["evidence"][0]["version"]
            assert detail["offset"] == 0 and detail["text"]
            if arm == "G":
                return [], "DONE"
            steps.append("read")
            return [("read", {"file_path": PATH})], ""
        if steps[-1] == "read":
            assert "invoice_totals" in result_text(result)
            steps.append("write")
            return [("write", {"file_path": PATH, "content": NEW})], ""
        if steps[-1] == "write":
            refs.append(re.findall(r"V[1-8]-[a-f0-9]{16}", json.dumps(msg["messages"]))[-1])
            steps.append("verify")
            return [("cairn_verify", {"ref": refs[0]})], ""
        assert steps[-1] == "verify" and json.loads(result_text(result))["status"] == "VERIFIED"
        return [], f"DONE [C:{refs[0]}@1]"

    out, got = send(choose, 5)
    assert out.returncode == 0 and len(got) == len(steps) + 1
    if arm == "B" and mode == "example":
        (ref,) = refs
        assert out.stdout.strip() == f"DONE [C:{ref}@1]".encode()
        line.verified(home, ref, line.response(got[-1], len(steps)), False)
    else:
        assert out.stdout.strip() == (b"DENIED" if mode == "stale" else b"DONE")
    assert head(repo) == pins.head and service.store.head() == rev
    assert (repo / PATH).read_bytes() == (NEW.encode() if refs or mode == "stale" else old)
    audit(home, profile, answer, got, shown)
    print("MESSAGE", mode, arm, len(got), answer["retrieval"]["decision"], flush=True)
