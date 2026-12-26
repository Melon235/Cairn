"""Opt-in isolated delivery tests. No API, dsh profile, or external database."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from cairn.artifacts import package, run_artifact
from cairn.binding import bind
from cairn.errors import CairnError
from cairn.git import git
from cairn.probes import sandbox
from cairn.safety import sha
from evaluation.development.flash.construction.exercise import (
    PUBLIC,
    SELECTOR,
    oracle,
    tree,
    write,
)

SECOND = b"""from app.rates.z31.r31 import blocks, fee

def test_rate():
    assert fee(blocks(1)) == 102
"""


def module(key, roots, path, function, data):
    return dict(
        key=key,
        roots=roots,
        tests=["tests/public"],
        minimum=[
            dict(
                key=key,
                expected_cases=[sha(f"{path}::{function}".encode())],
                test=dict(
                    runner="pytest", path=path, symbol=function, content_sha256=sha(data)
                ),
            )
        ],
    )


def policy():
    return dict(
        schema=1,
        project_id="shop",
        workspace_id="dev",
        package_roots=["__main__.py", "app"],
        modules=[
            module(
                "quote",
                ["app/core", "app/rates/z00"],
                SELECTOR.split("::")[0],
                "test_quantity",
                PUBLIC.encode(),
            ),
            module(
                "rates", ["app/rates/z31"], "tests/public/test_rate.py", "test_rate", SECOND
            ),
        ],
        examples=[
            dict(key=f"{label}-{request['route']}", request=request, expected=expected)
            for label, request, expected in oracle(32)
            if request["route"] in (0, 31, 32, 1023)
        ],
    )


def test_two_scopes_and_artifact(repo, tmp_path):
    write(repo, tree("baseline") | {"tests/public/test_rate.py": SECOND})
    git(repo, "add", "--", ".")
    git(repo, "commit", "-qm", "Synthetic release")
    cfg = tmp_path / "cfg"
    binding = bind(cfg, tmp_path / "memory", repo, "shop", "dev")
    start = binding.store.head()
    path = tmp_path / "approved.json"
    path.write_text(json.dumps(policy()))
    path.chmod(0o600)
    pin = sha(path.read_bytes())
    args = [
        Path(sys.executable).with_name("cairn"),
        "--config",
        cfg,
        "dsh-release",
        "--policy",
        path,
        "--policy-sha256",
        pin,
    ]
    for state in ["baseline", "partial", "complete"]:
        write(repo, tree(state))
        proc = subprocess.run(args, cwd=repo, capture_output=True, timeout=45)
        assert proc.returncode == (0 if state == "complete" else 2), proc.stderr
        row = json.loads(proc.stdout)
        assert [item["status"] for item in row["modules"]] == [
            "FAILED" if state == "baseline" else "PASSED",
            "PASSED",
        ], row
        assert row["members"] == 1065
        assert row["product"]["checked"] == 16
        assert row["disposition"] == ("PASSED" if state == "complete" else "BLOCKED")
        assert len(row["product"]["failed"]) == (0 if state == "complete" else 12)
        assert row["policy_sha256"] == pin
        assert binding.store.head() == start
        print(state, row["artifact_sha256"], row["disposition"], len(row["product"]["failed"]))
    path.write_bytes(path.read_bytes() + b"\n")
    proc = subprocess.run(args, cwd=repo, capture_output=True, timeout=15)
    assert proc.returncode == 1 and json.loads(proc.stderr)["error_code"] == "REVISION_CONFLICT"


@pytest.mark.parametrize("state", ["baseline", "partial", "complete"])
def test_all_routes_in_isolation(state, repo):
    app = package({p: b for p, b in tree(state).items() if not p.startswith("tests/")})
    cases = list(oracle(32))
    answers = run_artifact(sandbox(repo), app, [("current", [r for _, r, _ in cases])])
    passed = sum(got == expected for got, (_, _, expected) in zip(answers, cases, strict=True))
    assert passed == (4096 if state == "complete" else 1024)
    print(state, passed, sha(app))


def test_fresh_process_upgrade_and_isolation(repo, monkeypatch):
    monkeypatch.setenv("PRODUCT_PRIVATE", "unavailable")
    previous = package({"__main__.py": b'open("old", "w").write("8")\nprint("{}")\n'})
    current = package(
        {
            "__main__.py": b"""import os, json, sys
assert "PRODUCT_PRIVATE" not in os.environ and "CAIRN_DSN" not in os.environ
assert not any(os.path.exists(p) for p in ("/workspace","/packages","/proc","/home"))
print(json.dumps({"old": int(open("old").read())}))
"""
        }
    )
    result = run_artifact(
        sandbox(repo), current, [("previous", [{}]), ("current", [{}])], previous=previous
    )
    assert result == [{}, {"old": 8}]


@pytest.mark.parametrize(
    "source",
    [
        b'print("{}")\nprint("{}")',
        b"invalid @",
        b'print("null")',
        b'print("x"*3000000)',
        b"while True: pass",
    ],
)
def test_incomplete_products_do_not_pass(source, repo):
    with pytest.raises((CairnError, ValueError, TimeoutError)):
        run_artifact(
            sandbox(repo), package({"__main__.py": source}), [("current", [{}])], timeout=1
        )
