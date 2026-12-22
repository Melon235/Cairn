import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest

from cairn.binding import bind
from cairn.checks import CheckPlanningRequest, plan_checks
from cairn.code import snapshot
from cairn.errors import CairnError
from cairn.safety import digest, sha

TARGET = "tests/test_invoice.py"


@pytest.fixture
def example(repo, tmp_path):
    cfg = tmp_path / "config"
    test = repo / TARGET
    test.parent.mkdir()
    test.write_text(
        "import pytest\n"
        "@pytest.mark.parametrize('number', [1, 2])\n"
        "def test_number(number):\n    assert number > 0\n"
    )
    subprocess.run(["git", "add", TARGET], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "test"], cwd=repo, check=True)
    bound = bind(cfg, tmp_path / "home", repo, "shop", "dev")
    scope = dict(
        project_id="shop",
        workspace_id="dev",
        code_fingerprint=snapshot(repo).fingerprint,
        runtime_fingerprint=digest(["pytest", sys.version]),
    )
    case_ids = [digest("test_number[1]"), digest("test_number[2]")]
    loc = dict(
        runner="pytest",
        path=TARGET,
        symbol="test_number",
        content_sha256=sha(test.read_bytes()),
    )
    target = dict(key="number", test=loc, expected_cases=case_ids)
    run = dict(
        scope=scope,
        test=loc,
        origin="session",
        evidence_sha256=digest("original run"),
        exit_code=0,
        outcomes=[dict(case=c, status="passed") for c in case_ids],
    )

    def plan(*observations, targets=None, current=None):
        return plan_checks(
            bound,
            CheckPlanningRequest.model_validate(
                dict(
                    scope=current or scope,
                    targets=targets or [target],
                    observations=observations,
                )
            ),
        )

    return SimpleNamespace(
        run=run, scope=scope, loc=loc, target=target, plan=plan, cfg=cfg, bound=bound
    )


def test_deduplicates_work_preserving_all_keys_and_strictest_freshness(example):
    x = example
    other = dict(x.target, key="second", expected_cases=x.target["expected_cases"][::-1])
    assert x.plan()[0].reason == "NO_OBSERVATION"
    (row,) = x.plan(x.run, targets=[x.target, other])
    assert row.keys == ("number", "second")
    assert (row.action, row.origin) == ("COVERED", "session")
    (row,) = x.plan(x.run, targets=[x.target, dict(other, require_fresh=True)])
    assert (row.action, row.reason) == ("RUN", "FRESH_REQUIRED")
    (row,) = x.plan(x.run, targets=[x.target, dict(other, expected_cases=[])])
    assert (row.action, row.reason) == ("RUN", "UNKNOWN_INVENTORY")
    assert x.plan(x.run, targets=[dict(x.target, expected_cases=[])])[0].action == "RUN"
    with pytest.raises(ValueError, match="duplicate check key"):
        x.plan(x.run, targets=[x.target, x.target])
    with pytest.raises(ValueError, match="duplicate test identity"):
        x.plan(x.run, targets=[dict(x.target, expected_cases=x.target["expected_cases"] * 2)])


@pytest.mark.parametrize("status", ["failed", "error", "skipped", "unknown"])
def test_latest_attempt_blocks_stale_pass_and_partial_coalescing(example, status):
    x = example
    a, b = x.run["outcomes"]
    for run in (
        dict(x.run, outcomes=[a, dict(b, status=status)]),
        dict(x.run, outcomes=[a]),
        dict(x.run, outcomes=[a, a]),
        dict(x.run, outcomes=[a, b, a]),
        dict(x.run, outcomes=[]),
        dict(x.run, exit_code=1),
    ):
        (row,) = x.plan(x.run, run)
        assert row.action == "RUN" and row.evidence_sha256 is None
        assert x.plan(run, x.run)[0].action == "COVERED"


def test_later_overlapping_selector_supersedes_success_in_both_directions(example):
    x = example
    first, _ = x.run["outcomes"]
    narrow = dict(x.loc, symbol="test_number[1]")
    part = dict(x.run, test=narrow, outcomes=[first])
    single = dict(x.target, test=narrow, expected_cases=[first["case"]])
    for later in (
        dict(part, exit_code=1, outcomes=[dict(first, status="failed")]),
        dict(part, outcomes=[]),
        dict(part, outcomes=[dict(first, status="skipped")]),
        part,
    ):
        assert x.plan(x.run, later)[0].action == "RUN"
        assert x.plan(later, x.run)[0].action == "COVERED"
    assert x.plan(part, targets=[single])[0].action == "COVERED"
    failed = dict(x.run, exit_code=1, outcomes=[dict(first, status="failed")])
    assert x.plan(part, failed, targets=[single])[0].action == "RUN"
    other = dict(part, outcomes=[dict(case=digest("different"), status="passed")])
    assert x.plan(x.run, other)[0].action == "COVERED"


def test_scope_runtime_selector_and_worktree_drift(example, repo):
    x = example
    for field, value in (
        ("project_id", "other"),
        ("workspace_id", "main"),
        ("code_fingerprint", digest(1)),
        ("runtime_fingerprint", digest(2)),
    ):
        assert x.plan(dict(x.run, scope={**x.scope, field: value}))[0].action == "RUN"
    for field, value in (
        ("path", "other.py"),
        ("symbol", "test_refund"),
        ("runner", "unittest"),
        ("content_sha256", digest(3)),
    ):
        assert x.plan(dict(x.run, test={**x.loc, field: value}))[0].action == "RUN"
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        x.plan(x.run, current=dict(x.scope, project_id="other"))
    before = x.bound.store.head()
    for name in ("new.py", "design.md", TARGET):
        (repo / name).write_text("changed")
        with pytest.raises(CairnError, match="REVISION_CONFLICT"):
            x.plan(x.run)
        (row,) = x.plan(
            x.run, current=dict(x.scope, code_fingerprint=snapshot(repo).fingerprint)
        )
        assert row.action == ("REVIEW_SOURCE" if name == TARGET else "RUN")
    (repo / TARGET).unlink()
    assert (
        x.plan(x.run, current=dict(x.scope, code_fingerprint=snapshot(repo).fingerprint))[
            0
        ].action
        == "REVIEW_SOURCE"
    )
    (repo / TARGET).symlink_to(repo / "design.md")
    with pytest.raises(CairnError):
        x.plan(x.run, current=dict(x.scope, code_fingerprint=snapshot(repo).fingerprint))
    assert before == x.bound.store.head()


def test_cli_on_real_parametrized_handoff_never_writes_a_receipt(example, tmp_path, repo):
    x = example
    evidence = tmp_path / "checks.xml"
    command = [
        sys.executable,
        "-B",
        "-m",
        "pytest",
        "-p",
        "no:cacheprovider",
        "-q",
        f"--junitxml={evidence}",
        TARGET,
    ]
    run = subprocess.run(
        command,
        cwd=repo,
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
        check=True,
        capture_output=True,
    )
    actual = list(ET.parse(evidence).iter("testcase"))
    assert len(actual) == 2 and all(len(test) == 0 for test in actual)
    observation = dict(
        x.run,
        origin="handoff",
        exit_code=run.returncode,
        outcomes=[dict(case=digest(test.attrib["name"]), status="passed") for test in actual],
        evidence_sha256=sha(evidence.read_bytes()),
    )
    before = x.bound.store.head()
    request = dict(scope=x.scope, targets=[x.target], observations=[observation])

    def invoke(data):
        return subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-m",
                "cairn.cli",
                "--config",
                x.cfg,
                "plan-checks",
                "-",
            ],
            cwd=Path(tmp_path),
            capture_output=True,
            input=json.dumps(data).encode(),
        )

    p = invoke(request)
    assert p.returncode == 0, p.stderr
    [decision] = json.loads(p.stdout)["decisions"]
    assert decision == dict(
        keys=["number"],
        action="COVERED",
        origin="handoff",
        reason="MATCHED_PRIOR_RUN",
        evidence_sha256=sha(evidence.read_bytes()),
    )
    p = invoke(dict(request, bogus="do not print"))
    assert p.returncode == 1 and b"do not print" not in p.stderr
    assert json.loads(p.stderr)["error_code"] == "INVALID_REQUEST"
    (repo / "new.py").write_text("changed")
    p = invoke(request)
    assert p.returncode == 1 and json.loads(p.stderr)["error_code"] == "REVISION_CONFLICT"
    assert x.bound.store.head() == before
