"""Fail closed on a replay from a different submission or missing JUnit evidence."""

import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "g11_analyse", Path(__file__).with_name("analyse.py")
)
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)


def record(folder):
    log = folder / "start.log"
    xml = folder / "start.xml"
    log.write_bytes(b"pytest")
    xml.write_bytes(b'<testsuite><testcase classname="c" name="t"/></testsuite>')
    return dict(
        submission="locked",
        exit=0,
        log_sha256=a.sha(log),
        xml_sha256=a.sha(xml),
        outcomes={"c::t": "passed"},
    )


def test_replay_requires_same_delivery(tmp_path):
    data = record(tmp_path)
    a.verify_replay(tmp_path, "start", data, "locked")
    with pytest.raises(ValueError, match="submission"):
        a.verify_replay(tmp_path, "start", data, "other")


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
        a.verify_replay(tmp_path, "start", data, "locked")


def test_absent_tests_and_timeouts_are_explicit(tmp_path):
    empty = dict(command=[], outcomes={}, exit=None, submission="locked", xml_sha256=None)
    a.verify_replay(tmp_path, "start", empty, "locked")
    rec = record(tmp_path)
    with pytest.raises(ValueError):
        a.verify_replay(tmp_path, "start", empty, "locked")
    aborted = rec | {"exit": 124}
    with pytest.raises(ValueError):
        a.verify_replay(tmp_path, "start", aborted, "locked")
    a.verify_replay(tmp_path, "start", aborted | {"outcomes": {}}, "locked")
