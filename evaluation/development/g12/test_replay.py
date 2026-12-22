"""Fail closed on a replay from a different submission or missing JUnit evidence."""

import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "g12_analyse", Path(__file__).with_name("analyse.py")
)
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)


def record(folder):
    log = folder / "start.log"
    xml = folder / "start.xml"
    log.write_bytes(b"pytest")
    xml.write_bytes(b'<testsuite><testcase classname="c" name="t"/></testsuite>')
    return dict(
        command=[
            "python",
            "-B",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-p",
            "pytest_asyncio.plugin",
            "--tb=short",
            f"--junitxml={xml}",
            "tests/test_probe.py",
        ],
        submission="locked",
        exit=0,
        log_sha256=a.sha(log),
        xml_sha256=a.sha(xml),
        outcomes={"c::t": "passed"},
    )


def test_replay_requires_same_delivery(tmp_path):
    data = record(tmp_path)
    a.verify_replay(tmp_path, "start", data, "locked", tests=["tests/test_probe.py"])
    with pytest.raises(ValueError, match="submission"):
        a.verify_replay(tmp_path, "start", data, "other", tests=["tests/test_probe.py"])


@pytest.mark.parametrize("kind", ["missing", "unlinked", "changed", "rewritten", "log"])
def test_replay_requires_actual_evidence(tmp_path, kind):
    data = record(tmp_path)
    xml = tmp_path / "start.xml"
    if kind in ("missing", "unlinked"):
        xml.unlink()
        if kind == "unlinked":
            data["xml_sha256"] = None
    elif kind == "log":
        (tmp_path / "start.log").write_bytes(b"changed")
    else:
        xml.write_bytes(
            b'<testsuite><testcase classname="c" name="t"><failure/></testcase></testsuite>'
        )
        if kind == "rewritten":
            data["xml_sha256"] = a.sha(xml)
    with pytest.raises(ValueError):
        a.verify_replay(tmp_path, "start", data, "locked", tests=["tests/test_probe.py"])


def test_absent_tests_and_timeouts_are_explicit(tmp_path):
    empty = dict(command=[], outcomes={}, exit=None, submission="locked", xml_sha256=None)
    a.verify_replay(tmp_path, "start", empty, "locked", tests=[])
    rec = record(tmp_path)
    with pytest.raises(ValueError):
        a.verify_replay(tmp_path, "start", empty, "locked", tests=[])
    aborted = rec | {"exit": 124}
    with pytest.raises(ValueError):
        a.verify_replay(tmp_path, "start", aborted, "locked", tests=["tests/test_probe.py"])
    a.verify_replay(
        tmp_path, "start", aborted | {"outcomes": {}}, "locked", tests=["tests/test_probe.py"]
    )


@pytest.mark.parametrize(
    "damage",
    [
        "lost_xml",
        "lost_log",
        "source",
        "xml",
        "summary",
        "result",
        "code",
        "options",
        "exit",
        "partial",
        "role",
        "added",
    ],
)
def test_primary_run_rejects_unbound_proof(tmp_path, damage):
    import json

    from grade_evidence import artifacts, verify

    folder = tmp_path / "grade"
    folder.mkdir()
    delivery = tmp_path / "delivery.json"
    delivery.write_text(
        json.dumps(dict(case="UNIT", start="base", production={"src/mod.py": "abc"}, scope=[]))
    )
    name = "UNIT-candidate"
    xml = folder / (name + ".xml")
    log = folder / (name + ".log")
    log.write_bytes(b"actual")
    xml.write_bytes(b'<testsuite><testcase classname="tests.t" name="test_edge"/></testsuite>')
    report = folder / "grade.json"
    verdict = dict(
        case="UNIT",
        submission=a.sha(delivery),
        scope=[],
        target_count=1,
        keep_count=0,
        missing=[],
        regressions=[],
        behavior_pass=True,
        automated_pass=True,
    )
    report.write_text(json.dumps(verdict))
    node = "tests.t::test_edge"
    spec = dict(
        start="base", selectors={"tests/t.py": ["test_edge"]}, start_outcomes={node: "failure"}
    )
    result = dict(
        command=[
            "python",
            "-B",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-p",
            "pytest_asyncio.plugin",
            "--tb=short",
            "--junitxml=" + str(xml),
            "tests/t.py::test_edge",
        ],
        sources={"src/mod.py": "abc"},
        outcomes={node: "passed"},
        exit=0,
        log_sha256=a.sha(log),
    )
    record = folder / (name + ".json")
    record.write_text(json.dumps(result))
    time = dict(exit=0, artifacts=artifacts(folder))
    verify(folder, delivery, time, spec)
    if damage == "lost_xml":
        xml.unlink()
    if damage == "lost_log":
        log.unlink()
    if damage == "source":
        result["sources"]["src/mod.py"] = "other"
    if damage == "xml":
        xml.write_text(
            '<testsuite><testcase classname="tests.t" name="test_edge"><failure/></testcase></testsuite>'
        )
    if damage == "summary":
        verdict["missing"].append(node)
    if damage == "result":
        result["outcomes"][node] = "failure"
    if damage == "code":
        time["exit"] = 1
    if damage == "options":
        result["command"].append("--other")
    if damage == "exit":
        result["exit"] = 1
    if damage == "partial":
        result["outcomes"] = {}
    if damage == "role":
        verdict["case"] = "OTHER"
    if damage == "added":
        (folder / "extra").write_bytes(b"unknown")
    record.write_text(json.dumps(result))
    report.write_text(json.dumps(verdict))
    if damage not in ("lost_xml", "lost_log", "added"):
        # Claims still need to reconcile even when the artifact manifest itself matches.
        time["artifacts"] = artifacts(folder)
    with pytest.raises((AssertionError, ValueError)):
        verify(folder, delivery, time, spec)


@pytest.mark.parametrize(
    "message,expected",
    [
        ("ValueError: invalid", False),
        ("AssertionError", True),
        ("AssertionError: detail", True),
        ("assert 1 == 0", True),
        ("Failed: DID NOT RAISE KeyError", True),
        ("AttributeError: missing", False),
    ],
)
def test_project_only_assertion_like_failures(tmp_path, message, expected):
    data = record(tmp_path)
    xml = tmp_path / "start.xml"
    xml.write_text(
        f'<testsuite><testcase classname="c" name="t"><failure message="{message}">tests/test_probe.py:3: in t</failure></testcase></testsuite>'
    )
    data.update(exit=1, outcomes={"c::t": "failure"}, xml_sha256=a.sha(xml))
    assert (
        bool(a.verify_replay(tmp_path, "start", data, "locked", tests=["tests/test_probe.py"]))
        is expected
    )


@pytest.mark.parametrize(
    "last_file,allowed",
    [
        (None, False),
        ("src/feature.py", False),
        ("tests/test_other.py", False),
        ("tests/test_probe.py", True),
    ],
)
def test_credit_requires_innermost_visible_frame_in_sealed_tests(tmp_path, last_file, allowed):
    data = record(tmp_path)
    xml = tmp_path / "start.xml"
    frames = (
        f"tests/test_probe.py:9: in t\n    check()\n{last_file}:4: in check\n"
        if last_file
        else ""
    )
    xml.write_text(
        '<testsuite><testcase classname="c" name="t"><failure message="AssertionError">'
        + frames
        + "E   AssertionError</failure></testcase></testsuite>"
    )
    data.update(exit=1, outcomes={"c::t": "failure"}, xml_sha256=a.sha(xml))
    found = a.verify_replay(tmp_path, "start", data, "locked", tests=["tests/test_probe.py"])
    assert bool(found) is allowed


@pytest.mark.parametrize(
    "position,value",
    [(9, "--tb=no"), (10, "--junitxml=other.xml"), (11, "tests/test_other.py")],
)
def test_replay_must_invoke_the_original_tests_and_traceback(tmp_path, position, value):
    data = record(tmp_path)
    data["command"][position] = value
    with pytest.raises(ValueError, match="command"):
        a.verify_replay(tmp_path, "start", data, "locked", tests=["tests/test_probe.py"])
