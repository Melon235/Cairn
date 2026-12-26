"""One disclosed four-round SQLite task. Exercise host wiring, not model quality."""

import hashlib
import json
import os
import re
import sys

import pytest
import workflow
from discovery import INPUT, bind, commit, create, index
from materials import selected

from cairn.git import git
from cairn.safety import sha
from tests.integration.p17_product import ROOT

sys.path.append(str(ROOT / "tests"))
from tests.integration.dsh_flash_case import (  # noqa: E402
    assessment_flags,
    events,
    local_messages,
    run_flash,
)
from tests.integration.dsh_transport import MARKER, settings  # noqa: E402

TEST = "check/test_entry.py"


def public_case(stage):
    """Only the minimum for the host. Independent CLI tests verify the exact delivered bytes."""
    return (
        "import ast\nfrom pathlib import Path\n\n"
        "def test_entry():\n"
        f"    tree = ast.parse(Path({workflow.PATH!r}).read_text())\n"
        "    names = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}\n"
        f"    assert set({workflow.STEPS[:stage]!r}) <= names\n"
    ).encode()


def native(patch):
    # Keep the same headless, transport and model settings but remove the plugin before launch.
    rows = json.loads(patch.read_bytes())
    (entry,) = rows.pop()["insert"]
    assert entry["name"] == "cairn-dsh"
    (patch.parent / "node_modules/cairn-dsh").rename(patch.parents[3] / "unloaded")
    patch.write_text(json.dumps(rows))


def target_for(case):
    return dict(
        key="must",
        test=dict(path=TEST, runner="pytest", symbol="test_entry", content_sha256=sha(case)),
        require_fresh=True,
        expected_cases=[sha((TEST + "::test_entry").encode())],
    )


def assisted(home, env, case, stage, opaque):
    policy = {
        "schema": 1,
        "policy_id": "orders",
        "project_id": "opaque" if opaque else "sqlb",
        "workspace_id": "p17",
        "roots": ["sqlite_utils"],
        "test_roots": ["check"],
        "execution_mode": "isolated",
        "claim_templates": [
            {
                "key": "definition",
                "predicate": "defines_symbol",
                "path": "sqlite_utils/cli.py" if opaque else workflow.PATH,
                "subject": "add_column" if opaque else workflow.STEPS[stage - 1],
            }
        ],
        "probe_groups": [
            {
                "id": "basis",
                "adapter": "pytest_minimum",
                "endpoint_id": "pytest_v1",
                "minimum_keys": ["must"],
            }
        ],
    }
    flags = assessment_flags(home, policy, "assist")
    env["CAIRN_BWRAP"] = os.getenv("CAIRN_BWRAP", "/usr/bin/bwrap")
    minimum = home / "minimum.json"
    minimum.write_text(json.dumps([target_for(case)]))
    proof = home / "proof"
    proof.mkdir(mode=0o700)
    return [*flags, "--minimum", minimum, "--evidence-dir", proof]


def recall(message, repo, arm, stage):
    shown = [
        part["text"]
        for item in message["messages"]
        if item["role"] == "user"
        for part in item["content"]
        if part["type"] == "text" and MARKER in part["text"]
    ]
    if arm == "N":
        assert not shown
        return
    (context,) = shown
    (view,) = [json.loads(line) for line in context.splitlines() if line.startswith("{")]
    assert view["ranking"] == "LOCAL_BM25"
    facts = [e["title"] for e in view["evidence"] if e["kind"] == "IMPLEMENTATION_FACT"]
    assert facts and len(facts) == len(set(facts))
    assert all(p.startswith("sqlite_utils/") and (repo / p).is_file() for p in facts)
    print(
        "SOURCES",
        arm,
        stage,
        "facts",
        len(facts),
        "prior_entry",
        int(workflow.PATH in facts),
        flush=True,
    )


def response(message, n):
    # An assessment can append a new citation after a tool reply. Match by call ID.
    results = [
        block
        for item in message["messages"]
        if item["role"] == "user" and isinstance(item["content"], list)
        for block in item["content"]
        if block["type"] == "tool_result" and block["tool_use_id"] == f"tool_{n}_0"
    ]
    assert len(results) == 1
    assert not bool(results[0].get("is_error"))
    return results[0]


def verified(home, ref, result, opaque):
    raw = result["content"]
    if isinstance(raw, list):
        raw = raw[0]["text"]
    visible = json.loads(raw)
    assert visible["ref"] == ref and visible["status"] == "VERIFIED"
    trace = events(home)
    print(
        "REVIEW",
        home.name,
        trace[-1]["disposition"],
        "confirm_ms",
        [r["elapsed_ms"] for r in trace if r["event"] == "bridge" and r["op"] == "confirm"],
        flush=True,
    )
    if trace[-1]["disposition"] == "UNCONFIRMED":
        print(
            "REVIEW",
            home.name,
            "seal",
            [r["disposition"] for r in trace if r["event"] == "sealed"],
            "failed",
            sum(r["event"] == "seal_failed" for r in trace),
            "cited",
            [r["valid"] for r in trace if r["event"] == "cited"],
            "written",
            sum(r["event"] == "impact" for r in trace),
            flush=True,
        )
    assert trace[-1]["attempts"] == 1
    assert trace[-1]["disposition"] == ("INCOMPLETE" if opaque else "CHECKED")
    assert [r["outcome"] for r in trace if r["event"] == "observed"] == ["OBSERVED"]
    assert [r["valid"] for r in trace if r["event"] == "cited"] == [True]
    (file,) = (home / "proof").glob("review-*.jsonl")
    record = json.loads(file.read_text().splitlines()[-1])
    review = record["review"]
    assert not review["omissions"] and not review["conflicts"]
    static = ("UNKNOWN", "UNRESOLVED_SOURCE") if opaque else ("VERIFIED", "DEFINED")
    assert sorted((a["status"], a["reason"]) for a in review["assessments"].values()) == sorted(
        [static, ("VERIFIED", "EXACT_CASE_SET")]
    )
    assert review["minimum"] == [
        dict(key="must", action="RUN", reason="FRESH_REQUIRED", execution="FULFILLED")
    ]


def execute(home, repo, cfg, stage, arm, case, *, opaque=False):
    home.mkdir(mode=0o700)
    dsh, env = settings(home, cfg)
    if arm == "N":
        del env["CAIRN_DSN"], env["CAIRN_CONFIG"]
    flags = assisted(home, env, case, stage, opaque) if arm == "B" else ["--assessment", "off"]
    calls = []
    ref = None

    def choose(msg):
        nonlocal ref
        body = json.dumps(msg["messages"])
        tools = {tool["name"] for tool in msg["tools"]}
        assert (MARKER in body) == (arm != "N")
        assert ("cairn_read" in tools) == (arm != "N")
        assert ("cairn_verify" in tools) == (arm == "B")
        if calls:
            response(msg, len(calls))
        if not calls:
            recall(msg, repo, arm, stage)
            path = workflow.PATH if stage > 1 else "sqlite_utils/__main__.py"
            call = "read", dict(file_path=path)
        elif len(calls) == 1:
            call = (
                "write",
                dict(file_path=workflow.PATH, content=workflow.solution(stage).decode()),
            )
        elif arm == "B" and len(calls) == 2:
            ref = re.findall(r"V[1-8]-[a-f0-9]{16}", body)[-1]
            call = "cairn_verify", dict(ref=ref)
        else:
            return [], f"DONE [C:{ref}@1]" if ref else "DONE"
        calls.append(call[0])
        return [call], ""

    with local_messages(home, env, choose, limit=4) as received:
        output = run_flash(
            home,
            repo,
            env,
            dsh,
            flags,
            workflow.TASKS[stage - 1].encode(),
            patch=native if arm == "N" else None,
        )
    assert output.returncode == 0, (arm, stage, calls, output.returncode)
    assert calls == ["read", "write"] + (["cairn_verify"] if arm == "B" else [])
    assert len(received) == len(calls) + 1
    assert output.stdout.strip() == (f"DONE [C:{ref}@1]" if ref else "DONE").encode()
    if arm == "B":
        verified(home, ref, response(received[-1], 3), opaque)
    return len(received)


def test_unresolved_module_is_not_certified(tmp_path):
    # The upstream CLI contains a dynamic exec. A passing minimum cannot prove its binding.
    repo, cfg = tmp_path / "checkout", tmp_path / "cfg"
    case = public_case(1)
    create(repo, selected(INPUT / "sqlite", "sqlite") | {TEST: case})
    bind(tmp_path, repo, cfg, "opaque")
    assert index(repo, cfg, "sqlite_utils")["files"] == 8
    assert execute(tmp_path / "client", repo, cfg, 1, "B", case, opaque=True) == 4
    assert (repo / workflow.PATH).read_bytes() == workflow.solution(1)
    print("REVIEW", "original-cli", "UNRESOLVED_SOURCE", "INCOMPLETE", flush=True)


@pytest.mark.parametrize("arm", ["B", "G", "N"])
def test_line(tmp_path, arm):
    repo, cfg = tmp_path / "checkout", tmp_path / "cfg"
    create(repo, selected(INPUT / "sqlite", "sqlite"))
    assert not (repo / workflow.PATH).exists()
    if arm != "N":
        bind(tmp_path, repo, cfg, "sql" + arm.lower())
    delivered, arrivals = [], 0
    for stage in range(1, 5):
        if delivered:
            assert (repo / workflow.PATH).read_bytes() == delivered[-1]
        case = public_case(stage)
        (repo / TEST).parent.mkdir(exist_ok=True)
        (repo / TEST).write_bytes(case)
        commit(repo, "Public check for round " + str(stage))
        if arm != "N":
            summary = index(repo, cfg, "sqlite_utils")
            assert summary["files"] == (8 if stage == 1 else 9)
        assert git(repo, "status", "--porcelain") == b""
        arrivals += execute(tmp_path / str(stage), repo, cfg, stage, arm, case)
        changed = git(repo, "status", "--porcelain", "--untracked-files=all").splitlines()
        assert len(changed) == 1 and changed[0][3:] == workflow.PATH.encode()
        delivered.append((repo / workflow.PATH).read_bytes())
        assert delivered[-1] == workflow.solution(stage)
        commit(repo, workflow.TASKS[stage - 1])
        print("LINK", arm, stage, arrivals, flush=True)
    assert git(repo, "rev-list", "--count", "--all").strip() == b"9"
    digest = hashlib.sha256(b"\0".join(delivered)).hexdigest()
    assert digest == workflow.fingerprint()
    print("READY", arm, len(delivered), arrivals, digest, flush=True)
