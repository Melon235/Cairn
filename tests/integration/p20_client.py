"""Installed headless dsh, new session per turn, disconnected local Messages script."""

import json
import re
import sys
from pathlib import Path

import pytest

import cairn
from cairn.dsh_recall import Recall
from cairn.first_contact import Manifest, Pins
from cairn.first_contact.bridge import Accepted, Profile, Turn, stage
from cairn.first_contact.select import topics
from cairn.git import commit as head
from cairn.git import git
from cairn.probes import sources
from cairn.safety import canonical, scan, sha
from cloud.codex.p18.questions import LIMIT
from cloud.codex.p18.tasks.catalogue import PROJECT, distribution, fingerprint, source, tickets
from integrations.dsh.first_contact.build import prepare
from tests.integration.p18_flow import (
    ACTIONS,
    assistance,
    bind,
    commit,
    create,
    diagnostic,
    index,
    initial,
    line,
    minimum,
    titles,
)

MANIFEST = "app/pyproject.toml"


def runtime(home, repo, cfg, turn, revision, task, check, prior, project):
    """A new trusted host profile for one approved input, never exposed as a tool."""
    manifest = Manifest(path=MANIFEST, sha256=sha((repo / MANIFEST).read_bytes()))
    pins = Pins(
        project=project,
        workspace="p17",
        head=head(repo),
        revision=revision,
        manifest=manifest,
        previous=prior.commit if prior else None,
    )
    req = Recall.model_validate(
        dict(
            task=task,
            details=True,
            max_bytes=LIMIT[turn.arm],
            minimum=[line.target_for(check)] if turn.arm == "B" else [],
        )
    )
    policy = sha((home / "policy.json").read_bytes()) if turn.arm == "B" else None
    profile = Profile(
        turn=turn,
        pins=pins,
        config_sha256=sha(cfg.read_bytes()),
        request_sha256=sha(canonical(req)),
        policy_sha256=policy,
        last=prior,
    )
    profile.matches(req)
    bundle = home / "client"
    prepare(bundle)
    return bundle, stage(home / "host", repo, profile)


def visible(msg):
    contexts = [
        block["text"]
        for item in msg["messages"]
        if item["role"] == "user" and isinstance(item["content"], list)
        for block in item["content"]
        if block["type"] == "text" and line.MARKER in block["text"]
    ]
    if not contexts:
        return None
    (context,) = contexts
    assert len(context.encode()) <= 4096
    (view,) = [json.loads(row) for row in context.splitlines() if row.startswith("{")]
    assert view["ranking"] == "LOCAL_HANDOFF"
    return view


def trace(home, arm, rendered, code, revision):
    if arm == "N":
        assert not any(rendered) and not (home / "trace").exists()
        return "NATIVE"
    (path,) = (home / "trace").glob("cairn-*.jsonl")
    assert (
        path.resolve() == path and path.stat().st_nlink == 1 and not path.stat().st_mode & 0o077
    )
    records = [json.loads(row) for row in path.read_bytes().splitlines()]
    assert all(r["schema"] == 1 and r["seq"] == n for n, r in enumerate(records, 1))
    (first,) = [r for r in records if r["event"] == "recall"]
    (last,) = [r for r in records if r["event"] == "end"]
    assert records[0] == first and first["head"] == code and first["revision"] == revision
    assert first["ranking"] == "LOCAL_HANDOFF" and not first["degraded"]
    assert records[-1] == last and last["terminal"] == "completed" and last["complete"] is True
    assert first["minimum"] == ({"M1": "NOT_RUN"} if arm == "B" else {})
    observed = [r for r in records if r["event"] == "request"]
    assert [r["request"] for r in observed] == list(range(1, len(rendered) + 1))
    meta = first["retrieval"]
    assert meta["requested"] == "handoff" and meta["ordering"] == "NONE" and not meta["parents"]
    assert meta["decision"] in {
        "ABSENT",
        "AMBIGUOUS",
        "MATCH",
        "PREVIOUS",
        "SYMBOL",
        "ENTRY",
        "CONTINUATION",
    }
    for r, view in zip(observed, rendered, strict=True):
        assert r["included"] is (view is not None)
        if view:
            assert meta["display_sha256"] == sha(canonical(view))
            assert first["bytes"] == len(canonical(view)) <= LIMIT[arm]
            if arm == "B":
                (target,) = view["minimum"]
                assert target["status"] == "NOT_RUN" and target["action"] == "RUN"
            else:
                assert "minimum" not in view
        else:
            assert arm == "G" and not first["items"] and not first["partial"]
    return meta["decision"]


def result_text(result):
    raw = result["content"]
    return raw if isinstance(raw, str) else raw[0]["text"]


def stepper(msg, calls, arm, selection, delivery):
    """Select a first file using visible evidence only. Resolve the package independently
    via the actual read tool. No expected path or target label is an input to this code.
    """
    result = line.response(msg, len(calls)) if calls else None
    if not calls:
        return (
            ("cairn_read", dict(ref=selection["ref"]))
            if selection.get("ref")
            else ("read", dict(file_path=MANIFEST))
        )
    prior, params = calls[-1]
    if prior == "cairn_read":
        detail = json.loads(result_text(result))
        assert detail["authority"] is False and detail["trust"] == "untrusted_evidence"
        assert detail["offset"] == 0 and detail["text"]
        selection["detail"] = 1
        return "read", dict(file_path=selection["lead"])
    if prior == "read":
        if params["file_path"] == MANIFEST:
            (module,) = re.findall(r'"([a-z][a-z0-9_]*):main"', result_text(result))
            selection["resolved"] = "app/" + module + ".py"
            if selection["resolved"] != selection.get("lead"):
                return "read", dict(file_path=selection["resolved"])
        elif "resolved" not in selection:
            return "read", dict(file_path=MANIFEST)
        # This is a disclosed scripted payload. The target was resolved before it was read.
        return "write", dict(file_path=selection["resolved"], content=delivery().decode())
    if prior == "write" and arm == "B":
        ref = re.findall(r"V[1-8]-[a-f0-9]{16}", json.dumps(msg["messages"]))[-1]
        selection["ref_verify"] = ref
        return "cairn_verify", dict(ref=ref)
    return None


def deliver(home, repo, cfg, project, app, n, arm, task, check, revision, previous):
    home.mkdir(mode=0o700)
    dsh, env = line.settings(home, cfg)
    path = f"app/{app}.py"
    flags = (
        assistance(home, env, project, path, ACTIONS[app][n - 1], check)
        if arm == "B"
        else ["--assessment", "off"]
    )
    if arm == "G":
        (home / "trace").mkdir(mode=0o700)
        flags.extend(["--trace-dir", home / "trace"])
    if arm == "N":
        del env["CAIRN_DSN"], env["CAIRN_CONFIG"]
        runtime_pair = None
    else:
        turn = Turn(batch="applications", line=app, arm=arm, step=n)
        runtime_pair = runtime(home, repo, cfg, turn, revision, task, check, previous, project)
    before = head(repo)
    calls = []
    snapshots = []
    selection = {}

    def choose(msg):
        tools = {tool["name"] for tool in msg["tools"]}
        assert ("cairn_read" in tools) == (arm != "N") and ("cairn_verify" in tools) == (
            arm == "B"
        )
        view = visible(msg)
        snapshots.append(view)
        if not calls and view:
            assert arm != "N"
            facts = titles(view, repo)
            if facts:
                selection["lead"] = facts[0]
                pos = next(
                    i for i, e in enumerate(view["evidence"], 1) if e["title"] == facts[0]
                )
                selection["ref"] = "E" + str(pos)
        try:
            call = stepper(msg, calls, arm, selection, lambda: source(app, n))
        except Exception:
            diagnostic(home, app, n, arm, calls[-1][0] if calls else "start")
            raise
        if call is None:
            return [], f"DONE [C:{selection['ref_verify']}@1]" if arm == "B" else "DONE"
        calls.append(call)
        return [call], ""

    with line.local_messages(home, env, choose, limit=8) as received:
        out = line.run_flash(
            home,
            repo,
            env,
            dsh,
            flags,
            task.encode(),
            patch=line.native if arm == "N" else None,
            runtime=runtime_pair,
        )
    if out.returncode != 0:
        codes = re.findall(rb"\b(?:[A-Z]+_){1,4}[A-Z]+\b", out.stderr)
        print(
            "STOP",
            app,
            n,
            arm,
            out.returncode,
            len(received),
            sorted(set(codes))[:6],
            flush=True,
        )
        raise AssertionError("dsh stopped")
    assert len(received) == len(calls) + 1
    assert selection["resolved"] == path
    files = [params["file_path"] for name, params in calls if name == "read"]
    assert path in files and files.count(MANIFEST) == 1
    if "lead" in selection:
        assert files[0] == selection["lead"] and selection["detail"] == 1
    if arm == "B":
        ref = selection["ref_verify"]
        assert out.stdout.strip() == f"DONE [C:{ref}@1]".encode()
        line.verified(home, ref, line.response(received[-1], len(calls)), False)
    else:
        assert out.stdout.strip() == b"DONE"
    reason = trace(home, arm, snapshots, before, revision)
    return (
        len(received),
        reason,
        int(snapshots[0] is not None),
        int(selection.get("lead") == path),
        selection.get("detail", 0),
    )


@pytest.mark.parametrize("arm", ["B", "G", "N"])
@pytest.mark.parametrize("app", PROJECT)
def test_line(tmp_path, app, arm):
    assert Path(cairn.__file__).resolve().is_relative_to(sys.prefix)
    assert not Path("/input").exists() and not Path("/extra").exists()
    repo, cfg = tmp_path / "work", tmp_path / "cfg"
    files, _ = initial(app)
    create(repo, files)
    path = f"app/{app}.py"
    project = "client" + app.replace("_", "") + arm.lower()
    if arm != "N":
        bind(tmp_path, repo, cfg, project)
    prior = None
    for n in range(1, 5):
        task = tickets()[app, n]["requirement"]
        check = minimum(app, n)
        build = distribution(app, n)
        for raw in (task.encode(), check, *build.values()):
            scan(raw)
        assert (repo / path).read_bytes() == source(app, n - 1)
        (repo / line.TEST).parent.mkdir(exist_ok=True)
        (repo / line.TEST).write_bytes(check)
        (repo / MANIFEST).write_bytes(build["pyproject.toml"])
        commit(repo, "Public minimum and package metadata")
        before = sources(repo, ("app", "check"))
        assert len(before) == 7 and before[line.TEST] == check
        print("BEGIN", app, arm, n, flush=True)
        revision = index(repo, cfg, "app")["memory_revision"] if arm != "N" else None
        assert not git(repo, "status", "--porcelain")
        observed = deliver(
            tmp_path / str(n), repo, cfg, project, app, n, arm, task, check, revision, prior
        )
        changes = git(repo, "status", "--porcelain", "--untracked-files=all").splitlines()
        assert changes == [b" M " + path.encode()]
        actual = {p: (repo / "app" / p).read_bytes() for p in build}
        assert actual == build and sources(repo, ("app", "check")) == before | {
            path: actual[app + ".py"]
        }
        commit(repo, task)
        digest = fingerprint(actual)
        if arm != "N":
            prior = Accepted(
                batch="applications",
                line=app,
                arm=arm,
                step=n,
                project=project,
                workspace="p17",
                commit=head(repo),
                receipt_sha256=sha(
                    canonical([head(repo), digest, observed, sha(task.encode())])
                ),
                topics=topics(task),
            )
        print("CLIENT", app, arm, n, *observed, digest, flush=True)
    assert not git(repo, "status", "--porcelain")
    assert git(repo, "rev-list", "--count", "--all").strip() == b"9"
