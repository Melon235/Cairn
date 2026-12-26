"""Opt-in, real dsh. Inject a local synthetic HTTP transport only in the test child."""

import json
import os
import re
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from jsonschema import Draft202012Validator

from cairn.safety import sha

from .dsh_support import workspace
from .dsh_transport import PLUGIN, respond, settings

# Preserve the production adapter configuration. The child has no real credential.
# Exercise real pressure compaction without manufacturing a million-token prompt.
PRELOAD = """
import {readFileSync,writeFileSync} from 'node:fs';
import {join} from 'node:path';
if (process.argv.includes('--profile') && process.env.PRESSURE === "1") {
  const f=join(process.env.DSH_HOME,"profiles/cairn/cordis.patch.yml");
  const rows=JSON.parse(readFileSync(f));
  const c=rows.find(x=>x.id==='compaction-basic').config;
  Object.assign(c,{thresholdRatio:0.001,retainTokens:0});
  writeFileSync(f,JSON.stringify(rows));
}
const request=globalThis.fetch;
globalThis.fetch=(url, options)=>{
  if (String(url)!=='https://api.deepseek.com/anthropic/v1/messages')
    throw new Error('Unexpected transport');
  if (options.method !== 'POST') throw new Error("Unexpected verb");
  const headers = new Headers(options.headers);
  headers.set("x-loopback-first-ms",String(performance.now()));
  options = {...options,headers};
  return request("http://127.0.0.1:PORT/anthropic/v1/messages",options);
};
"""


@contextmanager
def local_messages(home, env, choose, *, pressure=False, timings=None, limit=16):
    received, errors = [], []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            try:
                assert self.path == "/anthropic/v1/messages"
                message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert "dsh_session_log" not in message and "dsh_plugin_packages" not in message
                if timings is not None:
                    timings.append(float(self.headers["x-loopback-first-ms"]))
                received.append(message)
                assert len(received) <= limit and message["model"] == "deepseek-flash"
                calls, answer = choose(message)
                respond(self, len(received), calls, answer)
            except Exception as exc:
                errors.append(exc)
                self.send_error(400)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        preload = home / "transport.mjs"
        preload.write_text(PRELOAD.replace("PORT", str(server.server_port)))
        env.update(NODE_OPTIONS=f"--import={preload.as_uri()}", PRESSURE=str(int(pressure)))
        worker = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        try:
            yield received
        finally:
            server.shutdown()
            worker.join()
        if errors:
            raise errors[0]


def run_flash(
    home, repo, env, dsh, flags, task, *, temporary=False, patch=None, runtime=None, clock=None
):
    plugin, cli = runtime or (PLUGIN, os.path.join(os.path.dirname(sys.executable), "cairn"))
    base = ["--env-only", "--cairn", cli]
    base.extend(["--preset", "flash", *flags])
    if temporary:
        command = ["node", plugin / "run.mjs", "--dsh", dsh, *base, "-"]
    else:
        subprocess.run(
            ["node", plugin / "install.mjs", *base],
            check=True,
            cwd=repo,
            env=env,
            capture_output=True,
            timeout=15,
        )
        if patch:
            patch(home / "runtime/profiles/cairn/cordis.patch.yml")
        command = [
            "node",
            dsh,
            "--profile",
            "cairn",
            "--permission-mode",
            "workspace-write",
            "--approval-policy",
            "never",
            "-",
        ]
    start = time.perf_counter()
    out = subprocess.run(
        command, input=task, env=env, cwd=repo, capture_output=True, timeout=60
    )
    if clock is not None:
        clock["dsh_ms"] = round(1000 * (time.perf_counter() - start))
    return out


@pytest.mark.parametrize("temporary", [False, True])
@pytest.mark.parametrize("mode", ["off", "shadow", "assist"])
def test_flash_route(service, repo, tmp_path, temporary, mode):
    workspace(service, repo)
    dsh, env = settings(tmp_path, tmp_path / "cfg")
    kinds = []

    def respond_to(msg):
        if "acting as a compaction engine" in json.dumps(msg["messages"][-1]):
            kinds.append("compaction")
            return [], "Refund limit under review."
        kinds.append("normal")
        if len(kinds) == 1:
            return [("read", {"file_path": "pkg/billing.py"})], "Reading"
        return [], "DONE"

    flags = [] if mode == "off" else assessment_flags(tmp_path, static_policy(), mode)
    with local_messages(tmp_path, env, respond_to, pressure=True) as received:
        out = run_flash(tmp_path, repo, env, dsh, flags, b"Check refund.", temporary=temporary)
    assert not out.returncode and out.stdout.strip() == b"DONE", (kinds, out.stderr[-2500:])
    assert kinds == ["normal", "compaction", "normal"]
    if mode != "off":
        records = events(tmp_path)
        for event in ["request", "usage"]:
            assert [r["kind"] for r in records if r["event"] == event] == [
                "main",
                "compaction",
                "main",
            ]
        assert records[-1]["disposition"] == ("CHECKED" if mode == "assist" else "SHADOW")
    print(
        json.dumps(
            dict(
                gate="E02",
                mode=mode,
                launch="temporary" if temporary else "installed",
                requests=kinds,
                models=[m["model"] for m in received],
                extensions=sorted({k for m in received for k in m if k.startswith("dsh_")}),
            )
        )
    )


@pytest.mark.parametrize(
    "breakage",
    [
        "endpoint",
        "compression",
        "choice",
        "retrieval",
        "provider",
        "compression_provider",
        "catalogue",
        "empty_catalogue",
        "retry",
        "web",
        "subagent",
        "compression_retry",
        "session-log-deepseek",
        "plugin-package-inventory-deepseek",
    ],
)
def test_flash_denied_before_transport(service, repo, tmp_path, breakage):
    dsh, env = settings(tmp_path, tmp_path / "cfg")

    def change(path):
        rows = json.loads(path.read_text())
        configs = {r["id"]: r.get("config") for r in rows if "id" in r}
        if breakage == "choice":
            configs["agent-default-model"]["model"] = "deepseek-v4-pro"
        elif breakage == "endpoint":
            configs["llm-deepseek"]["baseURL"] = "https://example.invalid"
        elif breakage == "compression":
            configs["compaction-basic"]["summarizationModel"] = "other"
        elif breakage == "provider":
            configs["agent-default-model"]["provider"] = "other"
        elif breakage == "compression_provider":
            configs["compaction-basic"]["summarizationProvider"] = "other"
        elif breakage == "catalogue":
            configs["llm-deepseek"]["models"].append({"id": "other", "contextWindow": 4096})
        elif breakage == "empty_catalogue":
            configs["llm-deepseek"]["models"] = []
        elif breakage in {"retry", "web", "subagent"}:
            name = {"retry": "llm-retry", "web": "tool-web", "subagent": "tool-subagent"}[
                breakage
            ]
            next(row for row in rows if row.get("id") == name)["disabled"] = False
        elif breakage == "compression_retry":
            configs["compaction-basic"]["compactionRetries"] = 1
        elif breakage in {"session-log-deepseek", "plugin-package-inventory-deepseek"}:
            next(row for row in rows if row.get("id") == breakage)["disabled"] = False
        else:
            rows[-1]["insert"][0]["config"]["retrieval"] = "auto"
        path.write_text(json.dumps(rows))

    with local_messages(tmp_path, env, lambda _: ([], "UNEXPECTED")) as received:
        result = run_flash(tmp_path, repo, env, dsh, [], b"Check refund.", patch=change)
    assert not received and result.returncode
    assert b"FLASH_ROUTE_DENIED" in result.stderr or b"POLICY_UNSUPPORTED" in result.stderr, (
        result.stderr[-500:]
    )
    reason = (
        "FLASH_ROUTE_DENIED" if b"FLASH_ROUTE_DENIED" in result.stderr else "POLICY_UNSUPPORTED"
    )
    print(json.dumps(dict(gate="E02", rejected=breakage, sent=len(received), reason=reason)))


def test_flash_lexical_only(service, repo, tmp_path, monkeypatch):
    from cairn import atlas
    from cairn.dsh_recall import Recall, recall

    workspace(service, repo)

    def forbidden(*args, **kwargs):
        pytest.fail("Attempt to start a non-lexical retrieval")

    from cairn.dsh_recall import AtlasEvidence, WorkerSession

    monkeypatch.setattr(WorkerSession, "__init__", forbidden)
    monkeypatch.setattr(AtlasEvidence, "__init__", forbidden)
    for key in atlas.VARIABLES:
        monkeypatch.setenv(key, "/never-used")
    rankings = []
    for n in range(20):
        info = recall(
            service,
            Recall(task=f"Check refund {n}", details=True),
            cwd=repo,
            retrieval="lexical",
            host_json=True,
        )
        assert info["memory"]["ranking"] == "LOCAL_BM25"
        assert info["retrieval"]["ordering"] == "NONE"
        assert info["retrieval"]["parents"] == 0
        rankings.append(info["memory"]["ranking"])
    print(json.dumps(dict(gate="E03", rankings=rankings)))


def assessment_flags(home, policy, mode):
    location = home / "policy.json"
    location.write_text(json.dumps(policy))
    location.chmod(0o600)
    trace = home / "trace"
    trace.mkdir(mode=0o700)
    return ["--assessment", mode, "--verification-policy", location, "--trace-dir", trace]


def static_policy():
    return {
        "schema": 1,
        "policy_id": "billing",
        "project_id": "shop",
        "workspace_id": "dev",
        "roots": ["pkg"],
        "test_roots": ["tests"],
        "claim_templates": [
            {
                "key": "definition",
                "subject": "refund",
                "path": "pkg/billing.py",
                "predicate": "defines_symbol",
            }
        ],
    }


def shadow_pair(tmp_path, repo, index, pressure=False):
    responses = []
    for mode in ("off", "shadow"):
        home = tmp_path / f"{mode}-{index}"
        home.mkdir(mode=0o700)
        dsh, env = settings(home, tmp_path / "cfg")
        flags = [] if mode == "off" else assessment_flags(home, static_policy(), mode)
        calls = []

        def choose(msg, calls=calls):
            calls.append(msg)
            if "acting as a compaction engine" in json.dumps(msg["messages"][-1]):
                return [], "Refund policy"
            if pressure and len(calls) == 1:
                return [("read", {"file_path": "pkg/billing.py"})], "Reading"
            return [], "DONE"

        with local_messages(home, env, choose, pressure=pressure):
            out = run_flash(home, repo, env, dsh, flags, f"Check refund {index}.".encode())
        assert out.returncode == 0 and out.stdout.strip() == b"DONE", out.stderr[-800:]
        if mode == "shadow":
            (log,) = (home / "trace").glob("assessment-*.jsonl")
            report = json.loads(log.read_text().splitlines()[0])
            expected = (
                ("VERIFIED", "DEFINED")
                if (repo / "pkg/billing.py").exists()
                else ("UNKNOWN", "UNRESOLVED_SOURCE")
            )
            assert report["checks"] == [
                dict(predicate="defines_symbol", status=expected[0], reason=expected[1])
            ]
            assert "refund" not in log.read_text()
        responses.append(
            [{k: m.get(k) for k in ("messages", "tools", "system", "model")} for m in calls]
        )
    assert responses[0] and responses[0] == responses[1]
    assert len(responses[0]) == (3 if pressure else 1)
    return {
        mode: [sha(json.dumps(m, sort_keys=True).encode()) for m in arm]
        for mode, arm in zip(("off", "shadow"), responses, strict=True)
    }


def test_flash_shadow(service, repo, tmp_path):
    workspace(service, repo)
    before = service.store.head()
    shadow_pair(tmp_path, repo, 0, pressure=True)
    assert before == service.store.head()


@pytest.mark.parametrize("empty", [False, True])
def test_flash_shadow_matrix(service, repo, tmp_path, empty):
    """E06. Same state, no server-side cache, 30 independent pairs of real dsh starts."""
    if not empty:
        workspace(service, repo)
    before = service.store.head()
    count = 5 if empty else 25
    for index in range(count):
        pressure = not empty and index % 5 == 0
        hashes = shadow_pair(tmp_path, repo, index, pressure=pressure)
        print(
            json.dumps(dict(gate="E06", empty=empty, index=index, pressure=pressure, **hashes)),
            flush=True,
        )
    assert before == service.store.head()
    print("matched pairs", count, "empty history", empty)


def events(home):
    (log,) = (home / "trace").glob("assessment-*.jsonl")
    return [json.loads(line) for line in log.read_text().splitlines()]


def test_long_turn_unchanged_shell(service, repo, tmp_path):
    """Exercise suspension, real tool results and worker rotation at frame 64."""
    workspace(service, repo)
    pin = service.store.head()
    dsh, env = settings(tmp_path, tmp_path / "cfg")
    flags = assessment_flags(tmp_path, static_policy(), "assist") + ["--max-changes", "1"]
    replies = 0

    def choose(msg):
        nonlocal replies
        if replies:
            (result,) = [
                block
                for item in msg["messages"][-3:]
                for block in item["content"]
                if isinstance(block, dict)
                and block.get("type") == "tool_result"
                and block.get("tool_use_id") == f"tool_{replies}_0"
            ]
            assert not result.get("is_error")
            assert str(repo) in json.dumps(result["content"])
        replies += 1
        if replies <= 100:
            return [
                ("bash", {"command": "pwd", "description": "Show the working directory"})
            ], ""
        return [], "DONE"

    with local_messages(tmp_path, env, choose, limit=101):
        out = run_flash(tmp_path, repo, env, dsh, flags, b"Inspect the workspace.")
    assert out.returncode == 0 and out.stdout.strip() == b"DONE", out.stderr[-600:]
    trace = events(tmp_path)
    assert trace[-1]["disposition"] == "CHECKED" and trace[-1]["requests"] == 101
    assert [r["changes"] for r in trace if r["event"] == "resumed"] == [0] * 100
    assert sum(r["event"] == "displayed" for r in trace) == 1
    assert service.store.head() == pin


def approved_flags(home, env, target):
    policy = static_policy()
    policy.update(
        execution_mode="isolated",
        probe_groups=[
            {
                "id": "basis",
                "adapter": "pytest_minimum",
                "endpoint_id": "pytest_v1",
                "minimum_keys": ["must"],
            }
        ],
    )
    flags = assessment_flags(home, policy, "assist")
    env["CAIRN_BWRAP"] = os.environ.get("CAIRN_BWRAP", "/usr/bin/bwrap")
    path = home / "minimum.json"
    target.update(
        require_fresh=True, expected_cases=[sha(b"tests/test_billing.py::test_refund")]
    )
    path.write_text(json.dumps([target]))
    proof = home / "proof"
    proof.mkdir(mode=0o700)
    return [*flags, "--minimum", path, "--evidence-dir", proof]


@pytest.mark.parametrize("temporary", [False, True])
def test_flash_assist(service, repo, tmp_path, temporary):
    _, _, target = workspace(service, repo)
    before = service.store.head()
    dsh, env = settings(tmp_path, tmp_path / "cfg")
    flags = approved_flags(tmp_path, env, target)
    ref = None

    def choose(msg):
        nonlocal ref
        payload = json.dumps(msg["messages"], ensure_ascii=False)
        assert "cairn_verify" in [tool["name"] for tool in msg["tools"]]
        if ref is None:
            ref = re.search(r"V[1-8]-[a-f0-9]{16}", payload)[0]
            return [("cairn_verify", {"ref": ref})], ""
        return [], "DONE [C:" + ref + "@1]"

    with local_messages(tmp_path, env, choose) as received:
        out = run_flash(
            tmp_path,
            repo,
            env,
            dsh,
            flags,
            b"Check refund and run the minimum.",
            temporary=temporary,
        )
    assert out.returncode == 0 and out.stdout.strip() == f"DONE [C:{ref}@1]".encode(), (
        out.stderr[-1000:]
    )
    records = events(tmp_path)
    assert len(received) == 2
    last = received[-1]["messages"][-1]["content"][-1]
    assert last["type"] == "tool_result"
    raw = last["content"]
    if isinstance(raw, list):
        raw = raw[0]["text"]
    assert raw.startswith("{"), (raw[:200], records)
    visible = json.loads(raw)
    schema = PLUGIN.parents[1] / "evaluation/development/flash/verify.result.schema.json"
    Draft202012Validator(json.loads(schema.read_text())).validate(visible)
    assert visible["status"] == "VERIFIED" and visible["ref"] == ref
    assert [r["valid"] for r in records if r["event"] == "cited"] == [True], records
    assert [r["request"] for r in records if r["event"] == "delivered"] == [2]
    assert records[-1]["disposition"] == "CHECKED" and records[-1]["attempts"] == 1, (
        records,
        out.stderr[-480:],
    )
    assert b"Cairn verification CHECKED" in out.stderr
    (file,) = (tmp_path / "proof").glob("review-*.jsonl")
    approved = json.loads(file.read_text().splitlines()[-1])
    assert approved["review"]["minimum"] == [
        dict(key="must", action="RUN", reason="FRESH_REQUIRED", execution="FULFILLED")
    ]
    assert ref not in json.dumps(records) and "refund" not in json.dumps(records)
    assert before == service.store.head()


@pytest.mark.parametrize("trial", range(20))
def test_flash_edit_revokes_prior_result(service, repo, tmp_path, trial):
    """The same HEAD can have a different current worktree after a real dsh edit."""
    from .dsh_case import AFTER, BEFORE, READ, edit

    _, _, target = workspace(service, repo)
    before = service.store.head()
    dsh, env = settings(tmp_path, tmp_path / "cfg")
    flags = approved_flags(tmp_path, env, target)
    refs = []
    calls = []

    def choose(msg):
        payload = json.dumps(msg["messages"], ensure_ascii=False)
        calls.append(1)
        if len(calls) == 1:
            refs.append(re.search(r"V[1-8]-[0-9a-f]{16}", payload)[0])
            return [READ], ""
        if len(calls) == 2:
            return [("cairn_verify", {"ref": refs[0]})], ""
        if len(calls) == 3:
            return [edit(BEFORE, AFTER)], ""
        if len(calls) == 4:
            for ref in re.findall(r"V[1-8]-[0-9a-f]{16}", payload):
                if ref not in refs:
                    refs.append(ref)
            return [("cairn_verify", {"ref": refs[0]})], ""
        if len(calls) == 5 and len(refs) == 2:
            return [("cairn_verify", {"ref": refs[1]})], ""
        return [], f"DONE [C:{refs[0]}@1] [C:{refs[-1]}@2]"

    with local_messages(tmp_path, env, choose) as received:
        out = run_flash(
            tmp_path,
            repo,
            env,
            dsh,
            flags,
            (
                f"Inspect refund case {trial}, edit the implementation and check again."
                if trial % 2
                else f"检查第 {trial} 个 refund 场景，修改实现后重新验证。"
            ).encode(),
            temporary=bool(trial % 2),
        )
    rows = events(tmp_path)
    assert out.returncode == 0 and len(received) == 6, (out.stderr[-600:], rows[-7:])
    assert len(refs) == 2 and "UNBOUND_REF" in json.dumps(received[4]["messages"][-1])
    assert [r["verdicts"] for r in rows if r["event"] == "observed"] == [
        ["VERIFIED"],
        ["CONTRADICTED"],
    ]
    assert [r["valid"] for r in rows if r["event"] == "cited"] == [False, True]
    assert [r["request"] for r in rows if r["event"] == "delivered"] == [3, 6]
    (impact,) = [r for r in rows if r["event"] == "impact"]
    assert impact["mode"] == "DIFF" and impact["files"] == 1 and impact["fresh"] == 1
    assert impact["counts"]["RECHECK"] == 2
    assert "refund" not in json.dumps(impact)
    assert [r["request"] for r in rows if r["event"] == "usage"] == list(range(1, 7))
    assert all(
        r["wrapped_bytes"] <= 2048 and r["bytes"] <= 2048
        for r in rows
        if r["event"] == "returned"
    )
    returned = [r["wrapped_bytes"] for r in rows if r["event"] == "returned"]
    assert len(returned) == 2
    assert rows[-1]["attempts"] == 2 and rows[-1]["disposition"] == "BLOCKED"
    (record,) = (tmp_path / "proof").glob("review-*.jsonl")
    final = json.loads(record.read_text().splitlines()[-1])
    assert final["answer"] == {"status": "REJECTED", "reason": "CITATION"}
    assert final["review"]["disposition"] == final["disposition"] == "BLOCKED"
    assert [r["bytes"] <= 256 for r in rows if r["event"] == "displayed" and r["delta"]] == [
        True
    ]
    assert before == service.store.head()
    print(
        json.dumps(
            dict(
                trial=trial,
                launch="temporary" if trial % 2 else "installed",
                cited=sum(r["valid"] for r in rows if r["event"] == "cited"),
                stale_rejected=sum(not r["valid"] for r in rows if r["event"] == "cited"),
                requests=len(received),
                delivered=[r["request"] for r in rows if r["event"] == "delivered"],
                measured=[r["request"] for r in rows if r["event"] == "usage"],
                returned_bytes=returned,
                displayed_bytes=[r["bytes"] for r in rows if r["event"] == "displayed"],
                observations=[r["verdicts"] for r in rows if r["event"] == "observed"],
                disposition=rows[-1]["disposition"],
            )
        )
    )


@pytest.mark.parametrize("lang", ["en", "zh"])
@pytest.mark.parametrize("cap", [512, 640, 768, 896])
def test_mandatory_overflow(service, repo, cap, lang):
    from cairn.dsh_recall import Recall, recall
    from cairn.errors import CairnError

    from .support import approve, create

    _, _, target = workspace(service, repo)
    task = "refund" if lang == "en" else "退款"
    approve(
        service, service.capture(create(service, key="overflow", title=task, body=task * 320))
    )
    before = service.store.head()
    with pytest.raises(CairnError, match="MANDATORY_CONTEXT_OVERFLOW"):
        recall(
            service,
            Recall(task=task, minimum=[target], max_bytes=cap, details=True),
            cwd=repo,
            retrieval="lexical",
            host_json=True,
        )
    assert before == service.store.head()
    print(
        json.dumps(dict(gate="E05", overflow=cap, lang=lang, code="MANDATORY_CONTEXT_OVERFLOW"))
    )
