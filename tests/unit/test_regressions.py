"""Observable assertions and snapshot-specific contrast evidence."""

import pytest
from pydantic import ValidationError

from cairn.checks import CheckScope
from cairn.checks import TestLocator as Locator
from cairn.regressions import (
    RegressionFiles,
    RegressionProbe,
    assertion_location,
    baseline_fingerprint,
    contrast,
)
from cairn.safety import digest, sha


@pytest.fixture
def case(tmp_path):
    f = tmp_path / "test_new.py"
    f.write_text("def test_new():\n    assert actual == 101\n")
    test = dict(
        runner="pytest", symbol="test_new", path=f.name, content_sha256=sha(f.read_bytes())
    )
    current = CheckScope(
        project_id="pr",
        workspace_id="dev",
        code_fingerprint=digest("final"),
        runtime_fingerprint=digest("py"),
    )
    before = current.model_copy(
        update=dict(
            code_fingerprint=baseline_fingerprint("a" * 40, {f.name: test["content_sha256"]})
        )
    )

    def result(scope, fail):
        return dict(
            scope=scope.model_dump(),
            test=test.copy(),
            origin="session",
            evidence_sha256=digest(str(fail)),
            exit_code=int(fail),
            outcomes=[
                dict(case=digest("limit"), status="passed"),
                dict(case=digest("above"), status="failed" if fail else "passed"),
            ],
        )

    return (
        tmp_path,
        current,
        before,
        dict(
            memory_id="past",
            record_version=digest("version"),
            check_id="above",
            test=test,
            baseline=result(before, True),
            current=result(current, False),
        ),
    )


def compare(case, fresh=True):
    root, scope, start, probe = case
    return contrast(root, RegressionProbe.model_validate(probe), scope, start, fresh=fresh)


def test_one_case_improved_control_stays_green(case):
    result = compare(case)
    assert result.step == "REVIEW_DIFFERENCE" and result.changed_cases == (digest("above"),)
    assert result.assertion.kind == "comparison" and result.assertion.line == 2
    assert "101" not in result.model_dump_json().replace(
        result.test.content_sha256, ""
    ).replace(digest("above"), "")
    assert compare(case, False).step == "REVIEW_SOURCE"


@pytest.mark.parametrize(
    "side,step", [("baseline", "CHECK_BASELINE"), ("current", "CHECK_CURRENT")]
)
@pytest.mark.parametrize(
    "error",
    [
        "empty",
        "skipped",
        "error",
        "duplicate",
        "handoff",
        "origin",
        "runtime",
        "project",
        "workspace",
        "exit",
        "test",
    ],
)
def test_incomplete_or_unrelated_run_never_counts(case, side, step, error):
    row = case[-1][side]
    if error == "empty":
        row["outcomes"] = []
    elif error in {"skipped", "error"}:
        row["outcomes"][0]["status"] = error
    elif error == "duplicate":
        row["outcomes"].append(row["outcomes"][0])
    elif error == "handoff":
        row["origin"] = "handoff"
    elif error in {"origin", "runtime"}:
        row["scope"]["code_fingerprint" if error == "origin" else "runtime_fingerprint"] = (
            digest("elsewhere")
        )
    elif error in {"project", "workspace"}:
        row["scope"][error + "_id"] = "elsewhere"
    elif error == "exit":
        row["exit_code"] = 1 - row["exit_code"]
    else:
        row["test"]["symbol"] = "test_something_else"
    result = compare(case)
    assert result.step == step and not result.changed_cases


@pytest.mark.parametrize("side", ["current", "baseline"])
def test_missing_side_runs_only_missing_comparison(case, side):
    del case[-1][side]
    assert compare(case).step == "RUN_" + side.upper()


def test_not_interchangeable(case):
    left = case[-1]["baseline"]
    right = case[-1]["current"]
    left["outcomes"].reverse()
    assert compare(case).step == "REVIEW_DIFFERENCE"
    left["exit_code"] = 0
    left["outcomes"][0]["status"] = "passed"
    assert compare(case).step == "NO_DIFFERENCE"
    left["evidence_sha256"] = right["evidence_sha256"]
    assert compare(case).step == "CHECK_CASES"
    left["evidence_sha256"] = digest("more")
    right["outcomes"].pop()
    assert compare(case).step == "CHECK_CASES"
    right["exit_code"] = 1
    right["outcomes"][0]["status"] = "failed"
    assert compare(case).step == "CHECK_CURRENT"


@pytest.mark.parametrize(
    "body,kind",
    [
        ("assert value", "condition"),
        ("assert value < 3", "comparison"),
        ("with pytest.raises(KeyError): miss()", "raises"),
        ("assert True", None),
        ("def inner(): assert value", None),
        ("pass", None),
        ("if", None),
        ("pass\ndef test_new(): assert x", None),
    ],
)
def test_static_locator_uses_only_the_exact_definition(tmp_path, body, kind):
    path = tmp_path / "check.py"
    path.write_text("raise RuntimeError('not imported')\ndef test_new():\n    " + body + "\n")
    test = Locator(
        runner="pytest",
        path=path.name,
        content_sha256=sha(path.read_bytes()),
        symbol="test_new",
    )
    found = assertion_location(tmp_path, test)
    assert (found.kind if found else None) == kind
    path.write_text("def test_new(): assert other\n")
    assert assertion_location(tmp_path, test) is None


def test_no_implicit_reuse_or_ambiguous_test(case):
    probe = case[-1]
    files = {probe["test"]["path"]: probe["test"]["content_sha256"]}
    assert RegressionFiles(files=files, probes=[probe])
    for items in (
        [probe, probe],
        [probe, dict(probe, check_id="new")],
        [dict(probe, test=dict(probe["test"], runner="unittest"))],
        [dict(probe, test=dict(probe["test"], symbol="test_case[one]"))],
    ):
        with pytest.raises(ValidationError):
            RegressionFiles(files=files, probes=items)
    with pytest.raises(ValidationError):
        RegressionFiles(files={"test_new.py": digest("changed")}, probes=[probe])


@pytest.mark.parametrize(
    ("body", "kind"),
    [
        ("self.assertEqual(actual, 3)", "comparison"),
        ("self.assertTrue(ready)", "condition"),
        ("with self.assertRaises(ValueError): fail()", "raises"),
        ("self.assertEqual(3, 3)", None),
        ("self.assertTrue(True, explanation)", None),
        ("client.assertEqual(actual, 3)", None),
        ("def inner(): self.assertEqual(actual, 3)", None),
        ("self.assertCustom(actual)", None),
    ],
)
def test_exact_class_method_assertion_never_imports_or_follows_helpers(tmp_path, body, kind):
    path = tmp_path / "case.py"
    source = (
        "raise RuntimeError('not executed')\nclass Checks:\n    def test_one(self):\n        "
        + body
        + "\n"
    )
    path.write_text(source)
    test = Locator(
        runner="unittest",
        path=path.name,
        content_sha256=sha(path.read_bytes()),
        symbol="Checks.test_one",
    )
    found = assertion_location(tmp_path, test)
    assert (found.kind if found else None) == kind
    assert found is None or found.line == 4
    assert assertion_location(tmp_path, test.model_copy(update={"symbol": "test_one"})) is None
    path.write_text(source * 2)
    duplicate = test.model_copy(update={"content_sha256": sha(path.read_bytes())})
    assert assertion_location(tmp_path, duplicate) is None
