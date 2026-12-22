"""Read pinned plans from the real project, never inherit a green test as a new result."""

import json
import os
import subprocess
import sys

import pytest

from cairn.code import snapshot
from cairn.errors import CairnError
from cairn.git import git
from cairn.handoff import HandoffRequest, plan_handoff
from cairn.safety import digest, sha
from tests.integration.test_lesson_verification import lesson as lesson

from .support import create


@pytest.fixture
def ready(service, lesson):
    lesson["sources"][0]["symbol"] = "retry"
    (mid,) = service.capture(create(service, "plan", **lesson)).accepted_ids
    state = service.read()
    rec = state.view.records[mid]
    source = rec.sources[1]
    target = dict(
        key="must",
        test=dict(
            path=source.path,
            content_sha256=source.content_sha256,
            runner="pytest",
            symbol=source.symbol,
        ),
        expected_cases=[digest("retry")],
    )
    return dict(
        task="Retry after a restart.",
        roots=["import.py"],
        focus=dict(modules=["import"]),
        scope=dict(
            project_id="shop",
            workspace_id="dev",
            code_fingerprint=state.code.fingerprint,
            runtime_fingerprint=digest("offline"),
        ),
        memory_revision=state.revision,
        lessons=[dict(memory_id=mid, record_version=rec.record_version)],
        minimum_keys=["must"],
        targets=[target],
    )


def request(service, payload):
    return plan_handoff(service.bound, HandoffRequest.model_validate(payload))


def test_gap_stays_visible_after_a_real_pass_and_an_independent_read(
    service, ready, tmp_path, repo
):
    run = subprocess.run(
        [sys.executable, "-B", "-m", "pytest", "-q", "test_import.py::test_retry"],
        cwd=repo,
        env={"PATH": os.environ["PATH"], "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
        capture_output=True,
        check=True,
    )
    ready["observations"] = [
        dict(
            scope=ready["scope"],
            test=ready["targets"][0]["test"],
            origin="session",
            exit_code=run.returncode,
            evidence_sha256=sha(run.stdout),
            outcomes=[dict(case=digest("retry"), status="passed")],
        )
    ]
    ready["scope"]["code_fingerprint"] = snapshot(repo).fingerprint
    plan = request(service, ready)
    assert not plan.remaining and not plan.stale_lessons
    (one,) = plan.lessons
    assert one.conditions == ("retry",) and one.exceptions == ("empty request",)
    assert one.cause_worktree_matches and one.cause.path == "import.py"
    mapped, gap = one.boundaries
    assert mapped.action == "VERIFY" and mapped.keys == ("must",)
    assert gap.action == "ADD_REGRESSION" and not gap.keys
    assert gap.check.check_id == "restart" and gap.check.exercise == "Restart before replay."
    assert "LESSON_CAUSE" in plan.navigation.entries[0].reasons
    cmd = [
        sys.executable,
        "-I",
        "-B",
        "-m",
        "cairn.cli",
        "--config",
        str(tmp_path / "cfg"),
        "plan-handoff",
        "-",
    ]
    reread = subprocess.check_output(
        cmd, input=json.dumps(ready).encode(), env={"PATH": os.environ["PATH"]}
    )
    assert json.loads(reread) == plan.model_dump(mode="json")
    assert service.store.head() == ready["memory_revision"]


def test_no_cross_scope_or_wrong_version(service, ready):
    for field, patch, code in (
        ("focus", dict(modules=["shipping"]), "NOT_FOUND"),
        ("focus", {}, "NOT_FOUND"),
        ("lessons", [dict(ready["lessons"][0], record_version="c" * 64)], "REVISION_CONFLICT"),
    ):
        with pytest.raises(CairnError, match=code):
            request(service, dict(ready, **{field: patch}))


def test_working_changes_then_stale_history(service, ready, repo):
    (repo / "import.py").write_text("def replay(key): return key\n")
    ready["scope"]["code_fingerprint"] = snapshot(repo).fingerprint
    before = request(service, ready)
    assert not before.lessons[0].cause_worktree_matches and not before.navigation.entries
    (repo / "test_import.py").write_text("def test_extra(): pass\n")
    ready["scope"]["code_fingerprint"] = snapshot(repo).fingerprint
    during = request(service, ready)
    assert during.lessons[0].boundaries[0].action == "REVIEW_SOURCE"
    assert during.minimum[0].action == "REVIEW_SOURCE"
    git(repo, "add", "import.py")
    git(repo, "commit", "-qm", "different cause")
    ready["scope"]["code_fingerprint"] = snapshot(repo).fingerprint
    after = request(service, ready)
    assert after.stale_lessons[0].memory_id == ready["lessons"][0]["memory_id"]
    assert not after.lessons and after.remaining == ("must",)


def test_unknown_test_selector_stays_unmapped(service, ready):
    ready["targets"][0]["test"]["symbol"] = "test_different"
    result = request(service, ready)
    assert result.lessons[0].boundaries[0].action == "UNMAPPED"


def test_refresh_rejects_mid_read_change(service, ready, repo, monkeypatch):
    from cairn import handoff

    orig = handoff.locate

    def injecting(*args):
        found = orig(*args)
        (repo / "test_unexpected.py").write_text("pass\n")
        return found

    monkeypatch.setattr(handoff, "locate", injecting)
    with pytest.raises(CairnError, match="REVISION_CONFLICT"):
        request(service, ready)


def test_same_named_definition_in_a_changed_file_stays_a_review_hint(service, ready, repo):
    (repo / "another.py").write_text("def retry(): pass\n")
    git(repo, "add", "another.py")
    git(repo, "commit", "-qm", "Unrelated definition")
    (repo / "import.py").write_text("def retry(key): return (key,)\n")
    ready.update(roots=["another.py", "import.py"], task="retry")
    ready["scope"]["code_fingerprint"] = snapshot(repo).fingerprint
    plan = request(service, ready)
    assert not plan.lessons[0].cause_worktree_matches
    first, second = plan.navigation.entries
    assert first.path == "import.py" and first.reasons == ("TASK_SYMBOL", "CHANGED_CAUSE")
    assert second.path == "another.py" and second.reasons == ("TASK_SYMBOL",)


def test_paired_pytest_results_link_a_real_gap_without_discharging_old_checks(
    service, ready, repo, tmp_path
):
    import xml.etree.ElementTree as ET

    from cairn.regressions import baseline_fingerprint

    initial = request(service, ready)
    assert initial.lessons[0].assertions[0].step == "WRITE_TEST"
    anchor = initial.lessons[0].examples[0]
    assert (anchor.test.path, anchor.test.symbol, anchor.line) == (
        "test_import.py",
        "test_retry",
        3,
    )
    test = repo / "test_restart.py"
    test.write_text(
        "from importlib import import_module\n"
        "def test_restart():\n"
        "    assert import_module('import').retry('  batch ') == 'batch'\n"
    )
    locator = dict(
        path=test.name,
        symbol="test_restart",
        content_sha256=sha(test.read_bytes()),
        runner="pytest",
    )
    before = snapshot(repo)
    suite = {test.name: locator["content_sha256"]}

    def observe(scope, version):
        proof = tmp_path / (version + ".xml")
        run = subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "--junitxml",
                str(proof),
                test.name,
            ],
            cwd=repo,
            env={"PATH": os.environ["PATH"], "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
            capture_output=True,
        )
        (node,) = ET.parse(proof).iter("testcase")
        assert node.find("error") is node.find("skipped") is None
        assert (
            run.returncode
            == int(version == "baseline")
            == int(node.find("failure") is not None)
        )
        return dict(
            scope=scope,
            test=locator,
            origin="session",
            exit_code=run.returncode,
            evidence_sha256=sha(proof.read_bytes()),
            outcomes=[
                dict(
                    case=digest([node.attrib["classname"], node.attrib["name"]]),
                    status="failed" if run.returncode else "passed",
                )
            ],
        )

    baseline = observe(
        dict(ready["scope"], code_fingerprint=baseline_fingerprint(before.head_commit, suite)),
        "baseline",
    )
    (repo / "import.py").write_text("def retry(key): return key.strip()\n")
    ready["scope"]["code_fingerprint"] = snapshot(repo).fingerprint
    probe = dict(**ready["lessons"][0], check_id="restart", test=locator, baseline=baseline)
    ready["regressions"] = dict(files=suite, probes=[probe])
    assert request(service, ready).lessons[0].assertions[0].step == "RUN_CURRENT"
    probe["current"] = observe(ready["scope"], "current")
    result = request(service, ready)
    assert result.remaining == ("must",)
    proposal = result.lessons[0].assertions[0]
    assert proposal.step == "REVIEW_DIFFERENCE" and proposal.assertion.line == 3
    assert proposal.changed_cases == (baseline["outcomes"][0]["case"],)
    assert result.lessons[0].boundaries[-1].action == "ADD_REGRESSION"
    printed = subprocess.check_output(
        [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "cairn.cli",
            "--config",
            str(tmp_path / "cfg"),
            "plan-handoff",
            "-",
        ],
        input=json.dumps(ready).encode(),
        env={"PATH": os.environ["PATH"]},
    )
    assert json.loads(printed) == result.model_dump(mode="json")
    assert service.store.head() == ready["memory_revision"]
    probe["check_id"] = "retry"
    with pytest.raises(CairnError, match="INVALID_REQUEST"):
        request(service, ready)
    probe["check_id"] = "restart"
    test.write_text("def test_restart(): pass\n")
    ready["scope"]["code_fingerprint"] = snapshot(repo).fingerprint
    assert request(service, ready).lessons[0].assertions[0].step == "REVIEW_SOURCE"
    probe["record_version"] = digest("other")
    with pytest.raises(ValueError, match="unbound"):
        request(service, ready)
