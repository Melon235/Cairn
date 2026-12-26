"""Explicit E13 and E14 integration suite. Requires Linux Bubblewrap and a disposable binding."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest

from cairn import dsh_assess, probes
from cairn.code import read_blobs, snapshot
from cairn.git import git
from cairn.safety import canonical, digest, sha

BASE = Path(__file__).resolve().parents[2]
GOLD = json.loads((BASE / "evaluation/development/flash/inventory.json").read_bytes())[-1]
TEST = "tests/test_sample.py"
SENTINEL = "SYNTHETIC_NEVER_PUBLISH"
ONE = b"""import os, socket
from pathlib import Path
import pytest
def test_check():
    print("SYNTHETIC_NEVER_PUBLISH", "passed")
    assert os.environ.get("HOME")=="/tmp"
    assert not ({"DEEPSEEK_API_KEY","CAIRN_DSN","CAIRN_CONFIG","CAIRN_HOST_FD","CAIRN_VERIFICATION_POLICY"} & os.environ.keys())
    assert not any(Path(p).exists() for p in [".git",".cairn","other.py","/home","/root","src/out.txt"])
    assert os.listdir("/sys/class/net") == ["lo"] if Path("/sys/class/net").exists() else len(socket.if_nameindex())<=1
    with pytest.raises(OSError):
        Path("src/unexpected.py").write_text("changed")
"""
MANY = b"""import pytest
@pytest.mark.parametrize("n",[1,2,3])
def test_check(n):
    assert n < 4
"""


def copy_release_sources(repo):
    """Run the committed public app in a temporary project against fixed expectations."""
    entries = {}
    # These checks run against the committed release, keeping the
    # previously observed public contract fixed. Historical reproduction
    # is separate (E08 / verify-dsh-history). No private parent required.
    for row in git(BASE, "ls-tree", "-rlz", "HEAD", "--", "src/cairn").split(b"\0"):
        if row.endswith(b".py"):
            meta, name = row.split(b"\t")
            mode, kind_name, oid, size = meta.split()
            assert (mode, kind_name) == (b"100644", b"blob")
            entries[name.decode()] = (oid.decode(), int(size))
    assert "src/cairn/claims.py" in entries and "src/cairn/cli.py" in entries
    for path, data in read_blobs(BASE, entries):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_bytes(data)


def inputs(repo, service, src=ONE, *, kind="pytest_minimum"):
    policy = dict(
        schema=1,
        policy_id="test",
        project_id="shop",
        workspace_id="dev",
        roots=["src"],
        test_roots=["tests"],
        execution_mode="isolated",
    )
    group = dict(id="batch", adapter=kind)
    targets = []
    if kind == "pytest_minimum":
        (repo / "src").mkdir()
        (repo / "tests").mkdir()
        (repo / "other.py").write_text("# not part of the source manifest")
        (repo / "src/out.txt").write_text(SENTINEL)
        (repo / TEST).write_bytes(src)
        group.update(endpoint_id="pytest_v1", minimum_keys=["check"])
        suffixes = ["[1]", "[2]", "[3]"] if src == MANY else [""]
        targets = [
            dict(
                key="check",
                test=dict(
                    path=TEST, symbol="test_check", runner="pytest", content_sha256=sha(src)
                ),
                expected_cases=[sha(f"{TEST}::test_check{s}".encode()) for s in suffixes],
                require_fresh=True,
            )
        ]
    else:
        copy_release_sources(repo)
        if kind == "request_fixture":
            group.update(
                endpoint_id="cairn_change_request_v1",
                fixture_ids=["modules-127", "modules-128", "modules-129"],
            )
            policy["claim_templates"] = [
                dict(
                    key="check",
                    predicate="accepts_fixture",
                    subject="ChangeRequest.model_validate",
                    expected="accepted",
                    probe_group="batch",
                    conditions=dict(operation="create", dimension="modules"),
                )
            ]
        else:
            group.update(endpoint_id="cairn_mcp_v1")
            policy["claim_templates"] = [
                dict(
                    key="check",
                    predicate="tool_set_equals",
                    subject="TOOLS",
                    expected=GOLD["tools"],
                    probe_group="batch",
                ),
                dict(
                    key="schema",
                    predicate="schema_equals",
                    subject="change_capture",
                    expected=GOLD["schemas"]["change_capture"],
                    probe_group="batch",
                ),
            ]
    policy.update(probe_groups=[group])
    state = snapshot(repo)
    request = dict(
        task="Check examples",
        head=state.head_commit,
        snapshot=state.fingerprint,
        revision=service.store.head(),
        minimum=targets,
    )
    return policy, request


def install(tmp_path, policy):
    f = tmp_path / "policy.json"
    f.write_bytes(canonical(policy))
    f.chmod(0o600)
    return f, dict(schema=1, turn_tag=uuid4().hex, epoch=0, policy_digest=digest(policy))


def body(plan, request):
    return dict(plan_id=plan["plan_id"], pin_id=plan["pin_id"], input=request)


def start(plan, request):
    return dict(
        **body(plan, request),
        group_id="batch",
        attempt_id=uuid4().hex,
        ordinal=1,
        remaining_ms=3000,
    )


def call(repo, f, header, op, request, key=None):
    env = {k: os.environ[k] for k in ("CAIRN_DSN", "PATH", "CAIRN_BWRAP") if k in os.environ}
    env.update(
        HOME=str(f.parent),
        CAIRN_CONFIG=str(f.parent / "cfg"),
        CAIRN_VERIFICATION_POLICY=str(f),
        DEEPSEEK_API_KEY=SENTINEL,
        PYTHONDONTWRITEBYTECODE="1",
    )
    cli = [str(Path(sys.executable).with_name("cairn")), "dsh-assess", "--host-json"]
    fds = ()
    if key is not None:
        r, w = os.pipe()
        os.write(w, key)
        os.close(w)
        env.update(CAIRN_HOST_FD="3")
        fds = (r,)
        cli = [
            sys.executable,
            "-I",
            "-c",
            f"import os,sys;os.dup2({r},3);os.execv(sys.argv[1],sys.argv[1:])",
            *cli,
        ]
    ident = dict(**header, op=op, request_id=uuid4().hex)
    try:
        result = subprocess.run(
            cli,
            cwd=repo,
            env=env,
            input=canonical(dict(**ident, body=request)),
            pass_fds=fds,
            capture_output=True,
            timeout=12,
        )
    finally:
        for fd in fds:
            os.close(fd)
    assert not result.returncode and SENTINEL.encode() not in result.stdout + result.stderr
    response = json.loads(result.stdout)
    assert ident.items() <= response.items()
    return response


@pytest.mark.parametrize("kind", ["single", "parametrized", "request_fixture", "mcp_inventory"])
def test_e13_approved(repo, service, tmp_path, kind):
    policy, request = inputs(
        repo,
        service,
        MANY if kind == "parametrized" else ONE,
        kind="pytest_minimum" if kind in ("single", "parametrized") else kind,
    )
    f, h = install(tmp_path, policy)
    key = os.urandom(32)
    response = call(repo, f, h, "plan", request)
    assert response["ok"], response
    plan = response["body"]
    probe = start(plan, request)
    response = call(repo, f, h, "probe", probe, key)
    assert response["ok"], response
    observed = response["body"]
    signed = observed["receipt"]
    run = signed["attempt"]
    assert run["outcome"] == "OBSERVED" and digest(run) == observed["artifact"]
    seal = dict(**body(plan, request), receipts=[signed])
    verdict = call(repo, f, h, "seal", seal, key)
    assert verdict["ok"], verdict
    review = verdict["body"]
    assert review["disposition"] == "CHECKED", review
    assert all(
        row["evidence"] == [observed["artifact"]] for row in review["assessments"].values()
    )
    if kind == "request_fixture":
        assert review["assessments"]["check"]["status"] == "CONTRADICTED"
        assert [r["accepted"] for r in run["result"]["cases"]] == [True, True, False]
    elif kind == "mcp_inventory":
        assert all(r["status"] == "VERIFIED" for r in review["assessments"].values())
        assert run["result"]["complete"] and sorted(run["result"]["tools"]) == GOLD["tools"]
    else:
        assert review["minimum"] == [
            dict(key="check", action="RUN", reason="FRESH_REQUIRED", execution="FULFILLED")
        ]
        assert {r["case"] for r in run["result"]["outcomes"]} == set(
            request["minimum"][0]["expected_cases"]
        )
    if kind == "single":
        for altered, ephemeral in [({**h, "turn_tag": uuid4().hex}, key), (h, os.urandom(32))]:
            error = call(repo, f, altered, "seal", seal, ephemeral)
            assert not error["ok"] and error["error"]["code"] == "OBSERVATION_MISMATCH"
        signed["attempt"]["elapsed_ms"] += 1
        assert call(repo, f, h, "seal", seal, key)["error"]["code"] == "OBSERVATION_MISMATCH"
    assert (
        service.store.head() == request["revision"]
        and snapshot(repo).fingerprint == request["snapshot"]
    )
    assert digest(policy) == sha(f.read_bytes())
    print(
        json.dumps(
            dict(
                gate="E13",
                approved=kind,
                elapsed_ms=run["elapsed_ms"],
                artifact=observed["artifact"],
                disposition=review["disposition"],
                unchanged=True,
            )
        )
    )


DENIED = [
    "scope",
    "workspace",
    "command",
    "unsafe_path",
    "source_changed",
    "outside_test_roots",
    "selector",
    "unapproved_key",
    "unapproved_group",
    "static",
    "no_inventory",
    "fixture",
    "credential",
    "symlink",
    "over_budget",
    "third_start",
    "bad_pin",
    "bad_plan",
    "no_channel",
    "permissions",
    "different_policy",
    "outside_repo",
    "request_overflow",
    "runtime_changed",
]


@pytest.mark.parametrize("case", DENIED)
def test_e13_refused_before_execution(repo, service, tmp_path, monkeypatch, case):
    """A real bound workspace, with a tripwire immediately before process launch."""
    launches = []
    monkeypatch.setattr(probes, "isolated", lambda *a: launches.append(True))
    if case != "no_channel":
        monkeypatch.setattr(dsh_assess, "_key", lambda: b"k" * 32)
    else:
        monkeypatch.delenv("CAIRN_HOST_FD", raising=False)
    policy, request = inputs(repo, service)
    loc = request["minimum"][0]["test"]
    if case == "scope":
        policy["project_id"] = "other"
    elif case == "workspace":
        policy["workspace_id"] = "other"
    elif case == "command":
        policy["probe_groups"][0]["command"] = "unapproved"
    elif case == "unsafe_path":
        loc["path"] = "../test.py"
    elif case == "source_changed":
        loc["content_sha256"] = "0" * 64
    elif case == "outside_test_roots":
        policy["test_roots"] = ["somewhere_else"]
    elif case == "selector":
        loc["symbol"] = "test_check -k other"
    elif case == "unapproved_key":
        policy["probe_groups"][0]["minimum_keys"] = ["nonexistent"]
    elif case == "static":
        policy["execution_mode"] = "static"
    elif case == "no_inventory":
        request["minimum"][0]["expected_cases"] = []
    elif case == "fixture":
        policy["probe_groups"][0]["fixture_ids"] = ["unapproved-input"]
    elif case == "credential":
        (repo / "src/secret.py").write_text("api_" + "key = '" + SENTINEL + "'")
    elif case == "symlink":
        git(repo, "add", TEST)
        (repo / "src/linked.py").symlink_to(tmp_path / "cfg")
        git(repo, "add", "src/linked.py")
    request["snapshot"] = snapshot(repo).fingerprint
    f, h = install(tmp_path, policy)
    if case == "permissions":
        f.chmod(0o644)
    if case == "request_overflow":
        request["task"] = "x" * 131072

    def send(op, data):
        raw = canonical(dict(**h, op=op, request_id=uuid4().hex, body=data))
        result = dsh_assess.dispatch(
            service, repo if case != "outside_repo" else tmp_path, f, raw
        )
        assert SENTINEL.encode() not in result
        return json.loads(result)

    result = send("plan", request)
    if result["ok"]:
        probe = start(result["body"], request)
        if case == "bad_pin":
            probe["pin_id"] = "0" * 64
        elif case == "bad_plan":
            probe["plan_id"] = "0" * 64
        elif case == "third_start":
            probe["ordinal"] = 3
        elif case == "unapproved_group":
            probe["group_id"] = "other"
        elif case == "over_budget":
            probe["remaining_ms"] = 30001
        elif case == "different_policy":
            f.write_bytes(canonical(dict(policy, policy_id="other")))
        elif case == "runtime_changed":
            monkeypatch.setattr(dsh_assess, "runtime_identity", lambda *_: "3" * 64)
        result = send("probe", probe)
    assert not result["ok"] and not launches and "body" not in result
    assert (
        service.store.head() == request["revision"]
        and snapshot(repo).fingerprint == request["snapshot"]
    )
    print(
        json.dumps(
            dict(
                gate="E13",
                denied=case,
                launches=len(launches),
                reason=result["error"]["code"],
                unchanged=True,
            )
        )
    )


@pytest.mark.parametrize(
    "source,status",
    [
        (b"def test_check():\n    print('3 passed')\n    assert False\n", "failed"),
        (b"def test_check():\n    print('3 passed')\n    raise RuntimeError()\n", "error"),
        (b"import pytest\ndef test_check():\n    pytest.skip()\n", "skipped"),
        (
            b"import pytest\n@pytest.mark.xfail\ndef test_check():\n    assert False\n",
            "skipped",
        ),
        (
            b"import pytest\n@pytest.fixture\ndef broken():\n    yield\n    raise RuntimeError()\n"
            b"def test_check(broken): pass\n",
            "error",
        ),
    ],
)
def test_real_outcomes(repo, source, status):
    result = probes.isolated(
        probes.sandbox(repo),
        {TEST: source},
        dict(adapter="pytest_minimum", selectors=[TEST + "::test_check"]),
        time.monotonic() + 3,
    )
    assert result and [row.status for row in result.outcomes] == [status]
    print(
        json.dumps(dict(gate="E13", test_sha256=sha(source), status=result.outcomes[0].status))
    )


@pytest.mark.parametrize("family", ["metadata", "pytest"])
def test_e14_probe_limits(repo, monkeypatch, family):
    """Explicitly opt in. Twenty real full-length deadlines take about 330 seconds."""
    box = probes.sandbox(repo)
    if family == "metadata":
        limit = 3
        job = dict(adapter="request_fixture", cases=dict(sample={}))
        files = {
            "src/cairn/__init__.py": b"",
            "src/cairn/changes.py": b"from pydantic import BaseModel\nclass ChangeRequest(BaseModel): pass\n",
        }
        path = "src/cairn/changes.py"
    else:
        limit = 30
        job = dict(adapter="pytest_minimum", selectors=[TEST + "::test_check"])
        files = {TEST: ONE}
        path = TEST
    children = []
    calls = []
    launch = subprocess.Popen
    stop = os.killpg

    def record(*args, **kwargs):
        child = launch(*args, **kwargs)
        children.append(child)
        return child

    def cancel(*args):
        calls.append(time.monotonic())
        return stop(*args)

    monkeypatch.setattr(subprocess, "Popen", record)
    monkeypatch.setattr(os, "killpg", cancel)
    for i in range(10):
        t0 = time.monotonic()
        assert probes.isolated(box, files, job, t0 + limit)
        normal_ms = (time.monotonic() - t0) * 1000
        slow = {**files, path: b"import time\ntime.sleep(75)\n" + files[path]}
        t1 = time.monotonic()
        with pytest.raises(TimeoutError):
            probes.isolated(box, slow, job, t1 + limit)
        end = time.monotonic()
        assert len(calls) == i + 1
        delay = calls[-1] - t1 - limit
        cleanup = end - calls[-1]
        assert -0.005 <= delay <= 0.25 and 0 <= cleanup <= 2
        for child in children:
            assert child.poll() is not None and not Path(f"/proc/{child.pid}").exists()
            assert not Path(child.args[child.args.index("/workspace") - 1]).exists()
        print(
            json.dumps(
                dict(
                    family=family,
                    trial=i + 1,
                    normal_ms=round(normal_ms, 2),
                    limit=limit,
                    delay_ms=round(1000 * delay, 2),
                    cleanup_ms=round(1000 * cleanup, 2),
                )
            ),
            flush=True,
        )
