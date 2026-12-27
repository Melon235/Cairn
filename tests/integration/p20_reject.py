"""Fail before loopback delivery on a bad handoff. An empty permitted view is different."""

import json
from pathlib import Path

import pytest

from cairn.first_contact.bridge import Turn
from cairn.git import commit as head
from tests.integration.p20_client import (
    MANIFEST,
    assistance,
    bind,
    commit,
    create,
    index,
    initial,
    line,
    minimum,
    runtime,
    trace,
    visible,
)


@pytest.fixture
def instance(tmp_path):
    repo, cfg = tmp_path / "work", tmp_path / "binding"
    assert not Path("/input").exists()
    files, _ = initial("envscan")
    check = minimum("envscan", 1)
    files[line.TEST] = check
    create(repo, files)
    bind(tmp_path, repo, cfg, "contact")
    commit(repo, "Bound application")
    revision = index(repo, cfg, "app")["memory_revision"]
    return repo, cfg, check, revision


def setup(instance, home, task, arm):
    repo, cfg, check, revision = instance
    home.mkdir(mode=0o700)
    dsh, env = line.settings(home, cfg)
    if arm == "G":
        (home / "trace").mkdir(mode=0o700)
        flags = ["--assessment", "off", "--trace-dir", home / "trace"]
    else:
        flags = assistance(home, env, "contact", "app/envscan.py", "inventory", check)
    turn = Turn(batch="guards", line="envscan", arm=arm, step=1)
    pair = runtime(home, repo, cfg, turn, revision, task, check, None, "contact")
    return dsh, env, flags, pair


@pytest.mark.parametrize(
    "mode",
    [
        "different_task",
        "dirty_manifest",
        "tampered_profile",
        "profile_scope",
        "workspace_head",
        "mismatched_minimum",
        "malformed_display",
    ],
)
def test_denied_before_transport(instance, tmp_path, mode):
    home = tmp_path / "host"
    repo, _, _, _ = instance
    task = "查看配置"
    arm = "B" if mode == "mismatched_minimum" else "G"
    dsh, env, flags, pair = setup(instance, home, task, arm)
    if mode == "different_task":
        task = "其他任务"
    elif mode == "dirty_manifest":
        (repo / MANIFEST).write_bytes(b"")
    elif mode == "tampered_profile":
        f = pair[1].parent / "profile.json"
        f.chmod(0o600)
        f.write_bytes(f.read_bytes() + b"\n")
    elif mode == "profile_scope":
        flags += ["--scope", '{"paths":["app"]}']
    elif mode == "workspace_head":
        (repo / "note.txt").write_text("Other commit")
        commit(repo, "Move HEAD")
    elif mode == "mismatched_minimum":
        f = home / "minimum.json"
        data = json.loads(f.read_bytes())
        data[0]["key"] = "optional"
        f.write_text(json.dumps(data))
    elif mode == "malformed_display":
        # Deliberately corrupt the response after the Python reader has accepted it.
        import sys

        f = home / "test-double"
        f.write_text(
            f"#!{sys.executable} -I\nimport json,subprocess,sys\n"
            f"out=subprocess.check_output([{str(pair[1])!r},*sys.argv[1:]],input=sys.stdin.buffer.read())\n"
            "data=json.loads(out)\n"
            "data['display']['evidence'][0]['text']='altered'\n"
            "print(json.dumps(data))\n"
        )
        f.chmod(0o500)
        pair = (pair[0], f)
    with line.local_messages(home, env, lambda _: ([], "UNEXPECTED"), limit=1) as got:
        out = line.run_flash(home, repo, env, dsh, flags, task.encode(), runtime=pair)
    assert not got and out.returncode != 0
    assert b"Cairn recall unavailable" in out.stderr + out.stdout


@pytest.mark.parametrize("arm", ["B", "G"])
def test_absent(instance, tmp_path, arm):
    repo, _, _, rev = instance
    home = tmp_path / "host"
    task = "解释 calibrate_telescope"
    dsh, env, flags, pair = setup(instance, home, task, arm)
    with line.local_messages(home, env, lambda _: ([], "DONE"), limit=1) as got:
        out = line.run_flash(home, repo, env, dsh, flags, task.encode(), runtime=pair)
    assert out.returncode == 0 and len(got) == 1
    view = visible(got[0])
    assert trace(home, arm, [view], head(repo), rev) == "ABSENT"
    if arm == "B":
        assert view and view["minimum"] and not view["evidence"]
    else:
        assert view is None


def test_changed_source_invalidates_read(instance, tmp_path):
    repo, _, _, rev = instance
    home = tmp_path / "host"
    task = "查看配置"
    dsh, env, flags, pair = setup(instance, home, task, "G")
    calls = []

    def choose(msg):
        if not calls:
            view = visible(msg)
            assert view["evidence"][0]["title"] == "app/envscan.py"
            (repo / "app/envscan.py").write_text("def replacement(): pass\n")
            calls.append("read")
            return [("cairn_read", {"ref": "E1"})], ""
        (result,) = [
            part
            for item in msg["messages"]
            if isinstance(item.get("content"), list)
            for part in item["content"]
            if part["type"] == "tool_result"
        ]
        assert result.get("is_error") and "untrusted_evidence" not in str(result)
        return [], "DENIED"

    with line.local_messages(home, env, choose, limit=2) as got:
        out = line.run_flash(home, repo, env, dsh, flags, task.encode(), runtime=pair)
    assert len(got) == 2 and out.returncode == 0 and out.stdout.strip() == b"DENIED"
    assert trace(home, "G", [visible(m) for m in got], head(repo), rev) == "ENTRY"
