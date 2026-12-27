"""Disclosed four-release script. Trace the exact source a real dsh client delivers."""

import json
import os
import re
import sys
from pathlib import Path

import pytest

import cairn
from cairn.git import commit as head
from cairn.git import git
from cairn.probes import sources
from cairn.safety import scan
from cloud.codex.p18.questions import LIMIT
from cloud.codex.p18.tasks.catalogue import (
    PRODUCTS,
    PROJECT,
    distribution,
    fingerprint,
    source,
    tickets,
)
from cloud.codex.p18.tasks.display import trace_display
from tests.integration.p18_boundaries import fresh, request

sys.path.append("/ops")
import line  # noqa: E402
from discovery import bind, commit, create, index  # noqa: E402

ACTIONS = {
    "envscan": ("inventory", "compare", "lint", "gate"),
    "envpack": ("compile_config", "compose", "select", "promote"),
    "stockbook": ("seed", "upgrade", "move", "shortages"),
    "readings": ("load", "totals", "correct", "page"),
    "notebook_api": ("create", "update", "remove", "changes"),
    "room_api": ("book", "bookings", "reschedule", "cancel"),
}


def initial(app):
    """No future deliveries, other clients' product trees, or test oracles."""
    project = PROJECT[app]
    # Third-party wheels are installed by the external product verifier only.
    # Every application has the same set of six initial source modules.
    (other,) = [p for p in PRODUCTS[project] if p != app]
    sibling = f"app/examples/{other}.py"
    files = {f"app/examples/{p}.py": source(p, 0) for p in PROJECT if p != app}
    files.update({"app/" + p: b for p, b in distribution(app, 0).items()})
    for body in files.values():
        scan(body)
    return files, sibling


def minimum(app, n):
    # A public structural minimum. The separate installed acceptance must still run.
    return (
        "import ast\nfrom pathlib import Path\n\n"
        "def test_entry():\n"
        f"    tree = ast.parse(Path('app/{app}.py').read_bytes())\n"
        "    commands = {a.name for a in tree.body if isinstance(a, ast.FunctionDef) and a.decorator_list}\n"
        f"    assert set({ACTIONS[app][:n]!r}) <= commands\n"
    ).encode()


def assistance(home, env, project_id, path, action, check):
    policy = {
        "schema": 1,
        "policy_id": "applications",
        "project_id": project_id,
        "workspace_id": "p17",
        "roots": ["app"],
        "test_roots": ["check"],
        "execution_mode": "isolated",
        "claim_templates": [
            dict(key="definition", predicate="defines_symbol", path=path, subject=action)
        ],
        "probe_groups": [
            dict(
                id="basis",
                adapter="pytest_minimum",
                endpoint_id="pytest_v1",
                minimum_keys=["must"],
            )
        ],
    }
    env["CAIRN_BWRAP"] = os.getenv("CAIRN_BWRAP", "/usr/bin/bwrap")
    plan = home / "minimum.json"
    plan.write_text(json.dumps([line.target_for(check)]))
    proof = home / "proof"
    proof.mkdir(mode=0o700)
    return [
        *line.assessment_flags(home, policy, "assist"),
        "--minimum",
        plan,
        "--evidence-dir",
        proof,
    ]


def titles(view, repo):
    facts = [e["title"] for e in view["evidence"] if e["kind"] == "IMPLEMENTATION_FACT"]
    assert len(facts) == len(set(facts))
    assert all(p.startswith("app/") and (repo / p).is_file() for p in facts)
    return facts


def visible(msg, repo, arm, path):
    context = [
        block["text"]
        for item in msg["messages"]
        if item["role"] == "user" and isinstance(item["content"], list)
        for block in item["content"]
        if block["type"] == "text" and line.MARKER in block["text"]
    ]
    if not context:
        assert arm in ("G", "N")
        return 0
    assert arm != "N"
    (text,) = context
    (view,) = [json.loads(row) for row in text.splitlines() if row.startswith("{")]
    assert view["ranking"] == "LOCAL_BM25"
    return int(path in titles(view, repo))


def diagnostic(home, app, step, arm, op):
    """Never log transcripts, tool arguments or the text of an exception."""
    codes = {
        "BAD_ENVELOPE",
        "RUN_NOT_ALLOWED",
        "VIEW_DRIFT",
        "BUDGET_EXHAUSTED",
        "UNBOUND_REF",
        "OBSERVATION_MISMATCH",
        "CHECK_INCOMPLETE",
    }
    data = []
    if arm == "B":
        for row in line.events(home):
            kind = row["event"]
            if kind in {"invalidated", "denied", "refresh_failed"}:
                why = row.get("reason")
                data.append([kind, why if why in codes else "OTHER"])
            elif kind in {"bridge", "requested", "observed", "impact", "returned"}:
                cost = row.get("elapsed_ms")
                data.append([kind, cost if type(cost) is int else 0])
    print("TOOL_FAILED", app, step, arm, op, json.dumps(data), flush=True)


def deliver(home, repo, cfg, project_id, app, step, arm, task, check, revision):
    home.mkdir(mode=0o700)
    path = f"app/{app}.py"
    dsh, env = line.settings(home, cfg)
    if arm == "N":
        del env["CAIRN_DSN"], env["CAIRN_CONFIG"]
    flags = (
        assistance(home, env, project_id, path, ACTIONS[app][step - 1], check)
        if arm == "B"
        else ["--assessment", "off"]
    )
    if arm == "G":
        (home / "trace").mkdir(mode=0o700)
        flags.extend(["--trace-dir", home / "trace"])
    calls = []
    included = []
    head_before = head(repo)
    ref = None
    mentioned = None

    def choose(msg):
        nonlocal ref, mentioned
        body = json.dumps(msg["messages"])
        tools = {tool["name"] for tool in msg["tools"]}
        included.append(line.MARKER in body)
        assert ("cairn_read" in tools) == (arm != "N")
        assert ("cairn_verify" in tools) == (arm == "B")
        if calls:
            try:
                line.response(msg, len(calls))
            except AssertionError:
                diagnostic(home, app, step, arm, calls[-1])
                raise
        if not calls:
            mentioned = visible(msg, repo, arm, path)
            call = "read", dict(file_path=path)
        elif len(calls) == 1:
            call = "write", dict(file_path=path, content=source(app, step).decode())
        elif len(calls) == 2 and arm == "B":
            ref = re.findall(r"V[1-8]-[a-f0-9]{16}", body)[-1]
            call = "cairn_verify", dict(ref=ref)
        else:
            return [], f"DONE [C:{ref}@1]" if ref else "DONE"
        calls.append(call[0])
        return [call], ""

    with line.local_messages(home, env, choose, limit=4) as received:
        answer = line.run_flash(
            home,
            repo,
            env,
            dsh,
            flags,
            task.encode(),
            patch=line.native if arm == "N" else None,
        )
    assert answer.returncode == 0 and len(received) == len(calls) + 1
    assert calls == ["read", "write"] + (["cairn_verify"] if arm == "B" else [])
    assert answer.stdout.strip() == (f"DONE [C:{ref}@1]" if ref else "DONE").encode()
    if arm == "B":
        line.verified(home, ref, line.response(received[-1], 3), False)
    shown = trace_display(home, arm, included, head_before, revision)
    return len(received), mentioned, shown


def inspect_handoff(repo, cfg, task, arm, check, path, sibling, previous):
    # A separate installed process. No guided view goes into the dsh prompt.
    req = request(
        task=task, max_bytes=LIMIT[arm], minimum=[line.target_for(check)] if arm == "B" else []
    )
    view = fresh(repo, cfg, req, previous)
    facts = titles(view, repo)
    if previous:
        assert facts and facts[0] == path
        outside = req.model_copy(update={"scope": request(scope={"paths": [sibling]}).scope})
        assert path not in str(fresh(repo, cfg, outside, previous))
    if arm == "B":
        (target,) = view["minimum"]
        assert target["action"] == "RUN" and target["status"] == "NOT_RUN"
    return int(path in facts)


@pytest.mark.parametrize("arm", ["B", "G", "N"])
@pytest.mark.parametrize("app", PROJECT)
def test_line(tmp_path, arm, app):
    assert Path(cairn.__file__).resolve().is_relative_to(sys.prefix)
    repo, cfg = tmp_path / "checkout", tmp_path / "cfg"
    assert not Path("/input").exists() and not Path("/extra").exists()
    files, sibling = initial(app)
    create(repo, files)
    path = f"app/{app}.py"
    project_id = "flow" + app.replace("_", "") + arm.lower()
    if arm != "N":
        bind(tmp_path, repo, cfg, project_id)
    previous = None
    for n in range(1, 5):
        row = tickets()[app, n]
        task = row["requirement"]
        assert (repo / path).read_bytes() == source(app, n - 1)
        check = minimum(app, n)
        (repo / line.TEST).parent.mkdir(exist_ok=True)
        (repo / line.TEST).write_bytes(check)
        build = distribution(app, n)
        (repo / "app/pyproject.toml").write_bytes(build["pyproject.toml"])
        scan(task.encode())
        scan(check)
        scan(build["pyproject.toml"])
        scan(build[app + ".py"])
        commit(repo, "Current public minimum and release version")
        before = sources(repo, ("app", "check"))
        assert set(before) == {p for p in files if p.endswith(".py")} | {line.TEST}
        assert len(before) == 7 and before[line.TEST] == check
        print("OPEN", app, arm, n, flush=True)
        guided = 0
        revision = None
        if arm != "N":
            summary = index(repo, cfg, "app")
            assert summary["files"] == sum(p.endswith(".py") for p in files)
            revision = summary["memory_revision"]
            guided = inspect_handoff(repo, cfg, task, arm, check, path, sibling, previous)
        assert not git(repo, "status", "--porcelain")
        arrivals, default, rendered = deliver(
            tmp_path / str(n), repo, cfg, project_id, app, n, arm, task, check, revision
        )
        changes = git(repo, "status", "--porcelain", "--untracked-files=all").splitlines()
        assert changes == [b" M " + path.encode()]
        actual = {p: (repo / "app" / p).read_bytes() for p in build}
        assert actual == build
        assert sources(repo, ("app", "check")) == before | {path: actual[app + ".py"]}
        commit(repo, task)
        if arm != "N" and previous:
            fresh(repo, cfg, request(task=task), previous, error="VERSION_UNRESOLVED")
        previous = head(repo)
        print(
            "DELIVERED",
            app,
            arm,
            n,
            arrivals,
            default,
            guided,
            fingerprint(actual),
            rendered,
            flush=True,
        )
    assert not git(repo, "status", "--porcelain")
    assert git(repo, "rev-list", "--count", "--all").strip() == b"9"
