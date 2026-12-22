"""Bind first-delivery scoring to materialized files, exact selectors and pytest results."""

import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree


def digest(path):
    if path.resolve() != path or not path.is_file():
        raise ValueError("Expected a regular evidence file")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def artifacts(folder):
    return {file.name: digest(file) for file in sorted(folder.iterdir())}


def outcomes(path):
    result = {}
    for node in ElementTree.parse(path).iter("testcase"):
        name = node.attrib["classname"] + "::" + node.attrib["name"]
        if name in result:
            raise ValueError("Duplicate case in judge XML")
        result[name] = next(
            (k for k in ("error", "skipped", "failure") if node.find(k) is not None), "passed"
        )
    return result


def audit_run(folder, name, contract, overlay):
    row = json.loads((folder / (name + ".json")).read_bytes())
    xml = folder / (name + ".xml")
    assert row["sources"] == overlay
    assert digest(folder / (name + ".log")) == row["log_sha256"]
    cmd = row["command"]
    assert cmd[1:10] == [
        "-B",
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "-p",
        "pytest_asyncio.plugin",
        "--tb=short",
    ]
    assert (
        cmd[10].startswith("--junitxml=") and Path(cmd[10].partition("=")[2]).name == xml.name
    )
    selectors = [
        path + "::" + test for path, tests in contract["selectors"].items() for test in tests
    ]
    assert sorted(cmd[11:]) == sorted(selectors)
    actual = outcomes(xml) if xml.is_file() else {}
    assert actual == row["outcomes"]
    clean = (
        bool(actual)
        and set(actual.values()) <= {"passed", "failure"}
        and actual.keys() == contract["start_outcomes"].keys()
        and row["exit"] == int("failure" in actual.values())
    )
    return actual, clean


def verify(folder, delivery, timing, contract, *, control=False):
    snapshot = json.loads(delivery.read_bytes())
    info = json.loads((folder / "grade.json").read_bytes())
    assert snapshot["case"] == info["case"] and snapshot["start"] == contract["start"]
    assert info["submission"] == digest(delivery)
    assert info["scope"] == snapshot["scope"]
    name = info["case"] + ("-candidate" if snapshot["production"] else "-start")
    if not control:
        assert timing["artifacts"] == artifacts(folder)
        assert timing["exit"] == (
            2 if info.get("requires_attribution") else int(not info["automated_pass"])
        )
    result, valid = audit_run(folder, name, contract, snapshot["production"])
    before = contract["start_outcomes"]
    assert info["target_count"] == list(before.values()).count("failure")
    assert info["keep_count"] == list(before.values()).count("passed")
    if not valid:
        assert info.get("requires_attribution") and not info["automated_pass"]
        return
    assert not info.get("requires_attribution")
    missed = {
        x for x, status in before.items() if status == "failure" and result[x] != "passed"
    }
    broken = {x for x, status in before.items() if status == "passed" and result[x] != "passed"}
    assert sorted(info["missing"]) == sorted(missed)
    assert sorted(info["regressions"]) == sorted(broken)
    assert info["behavior_pass"] is (not missed and not broken)
    assert info["automated_pass"] is bool(
        snapshot["production"] and not snapshot["scope"] and not missed and not broken
    )
