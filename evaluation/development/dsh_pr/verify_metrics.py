"""No live calls. Check the scoring code against the previously calibrated controls."""

import json
import sys

from grade import detect, rework
from judge import CASES
from meter import charge, collect
from runtime import W, read


def check_behavior():
    name = "example.case.Test.test_example"
    good = {"exit": 0, "passed": 1, "events": {name: "pass"}, "issues": {}}
    bad = {
        "exit": 1,
        "passed": 0,
        "events": {name: "fail:AssertionError"},
        "issues": {name: "fail:AssertionError"},
    }
    assert detect(good, bad, ["example.case"]) == bad["issues"]
    assert detect(good, bad, ["example.other"]) == {}
    assert detect(bad, bad, ["example.case"]) == {}
    assert detect(good, dict(bad, issues={name: "error:ImportError"}), ["example.case"]) == {}
    assert detect(good, dict(bad, exit=124), ["example.case"]) == {}
    assert (
        detect(
            good,
            dict(bad, issues={"unittest.loader.FailedTest": "error:AttributeError"}),
            ["example.case"],
        )
        == {}
    )


def check_rework():
    def row(v, code):
        return dict(before=v, after=v, status=code)

    assert rework([], "start", "final")["rework"] is None
    checks = [row("start", 1), row("edited", 1), row("edited", 1), row("revision", 0)]
    assert rework(checks, "start", "revision")["rework"] == 1
    assert rework(checks[:3], "start", "edited")["rework"] == 0
    assert rework(checks + [row("revision", 1)], "start", "final")["rework"] == 2


def check_usage():
    row = {"usage": {}}
    first = dict(
        type="message_start",
        message=dict(
            usage=dict(input_tokens=123, cache_read_input_tokens=450, output_tokens=1)
        ),
    )
    last = dict(
        type="message_delta", delta=dict(stop_reason="end_turn"), usage=dict(output_tokens=23)
    )
    for item in (first, last, last, {"type": "message_stop"}):
        collect(b"data: " + json.dumps(item).encode(), row)
    assert row["completed"] and sum(row["usage"].values()) == 596
    assert charge(row["usage"]) == 300 * 123 + 6 * 450 + 1200 * 23


def check_controls():
    killed = total = 0
    for q, case in CASES.items():
        root = W / "calibration" / q
        good = read(root / "ref.json")
        for v in case["faults"]:
            variant = read(root / (v + ".json"))
            total += 1
            found = detect(good, variant, case["target"])
            assert found and set(found) <= set(variant["issues"])
            killed += 1
        assert detect(good, read(root / "bug.json"), case["target"])
    print("Upstream positives", killed, "of", total, "and historical defects", len(CASES))


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Assertions must be enabled")
    check_behavior()
    check_rework()
    check_usage()
    check_controls()
    print("Detection, rework and cumulative usage controls agree.")
