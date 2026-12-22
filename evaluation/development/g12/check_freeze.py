"""Recheck frozen source files, independent controls, paired order and optional local inputs."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import history

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(base, files):
    for rel, fingerprint in files.items():
        path = base / rel
        assert path.resolve() == path and path.is_relative_to(base)
        if sha(path) != fingerprint:
            raise ValueError(f"frozen input differs: {rel}")


def check_assignments(assignments, order):
    starts = {row["id"]: row["start"] for row in history.read("cases.json")}
    briefs = history.read("briefs.json")
    assert len(starts) == len(briefs) == 12 and starts.keys() == briefs.keys()
    assert len(assignments) == 24 and len({v["task"] for v in assignments}) == 12
    expected = []
    for case, first in order:
        start = starts[case]
        content = json.dumps({"start": start, **briefs[case]}, ensure_ascii=False, indent=2)
        task = hashlib.sha256((content + "\n").encode()).hexdigest()
        for arm in (first, {"A": "B", "B": "A"}[first]):
            expected.append(dict(case=case, arm=arm, start=start, task=task))
    assert assignments == expected


def check(private=None):
    frozen = history.read("freeze.json")
    verify_inputs(frozen)
    if private:
        verify(private, frozen["private"])
        print("Retained inputs verified", len(frozen["private"]))
    return frozen


def verify_inputs(frozen):
    """Validate the task set. Validation alone does not enable the trial host."""
    verify(ROOT, frozen["repository"])
    prefix = HERE.relative_to(ROOT)
    for p in (
        "assignment.md",
        "guide.md",
        "judge.py",
        "metrics.py",
        "protocol.md",
        "calibration.json",
        "grade_evidence.py",
        "cases.json",
        "facts.json",
        "order.json",
        "check_freeze.py",
    ):
        assert str(prefix / p) in frozen["repository"]
    contracts = history.read("calibration.json")
    order = history.read("order.json")
    assert set(contracts) == {q for q, _ in order}
    assert len(contracts) == len(order) == 12 and sum(s == "B" for _, s in order) == 6
    for group in "HX":
        arms = [side for task, side in order if task[0] == group]
        assert arms.count("A") == arms.count("B") == 3
    assert {q: history.equivalent(q) for q in contracts} == frozen["equivalent_facts"]
    before = [v for h in contracts.values() for v in h["start_outcomes"].values()]
    assert frozen["behavior_counts"] == {
        "instances": len(before),
        "red": before.count("failure"),
        "green": before.count("passed"),
    }
    assert frozen["behavior_counts"] == dict(instances=296, red=135, green=161)
    assert all(
        set(r["start_outcomes"].values()) == {"failure", "passed"} for r in contracts.values()
    )
    cases = {q["id"]: q for q in history.read("cases.json")}
    facts = history.read("facts.json")
    inventory = history.read("minimum.json")
    briefs = history.read("briefs.json")
    locations = history.read("locations.json")
    assert sum(len(v["faults"]) for v in cases.values()) == 55
    assert sum(len(v) for v in inventory.values()) == 48
    assert sum(len(t["expected_cases"]) for v in inventory.values() for t in v) == 68
    for ident, c in cases.items():
        assert c["start"] == contracts[ident]["start"] == facts[ident]["start"]
        assert c["reference"] == contracts[ident]["reference"]
        assert c["selectors"] == contracts[ident]["selectors"]
        assert set(locations[ident]) and all(locations[ident].values())
        tests = contracts[ident]["tests"]
        assert tests["tests/test_g12_" + ident.lower() + ".py"] == sha(
            HERE / "probes" / (ident + ".py")
        )
        assert tests["tests/test_blind_" + ident.lower() + ".py"] == sha(
            HERE / "blind" / (ident + ".py")
        )
        states = contracts[ident]["start_outcomes"]
        for family in ("test_g12_", "test_blind_"):
            assert any(family in name and value == "failure" for name, value in states.items())
        assert all(
            value == "passed" or "test_g12_" in name or "test_blind_" in name
            for name, value in states.items()
        )
        controls = contracts[ident]["controls"]
        assert controls.keys() == set(c["faults"]) | {"equivalent"}
        assert not controls["equivalent"] and controls["gap"]
        assert all(
            controls[k]
            and all(
                ("test_g12_" in node or "test_blind_" in node) and node in states
                for node in controls[k]
            )
            for k in c["faults"]
        )
        assert history.fixtures(ident, "A") == history.fixtures(ident, "B")
        step = facts[ident]["fact"]
        assert step["boundary_check"]["id"] not in briefs[ident]["minimum"]
        assert {i["id"] for i in step["checks"]} <= set(briefs[ident]["minimum"])
        assert len(inventory[ident]) == len(step["checks"]) + 2
        assert len(set(briefs[ident]["minimum"].values())) == len(inventory[ident])
        for target in inventory[ident]:
            src = target["test"]
            assert tests[src["path"]] == src["content_sha256"]
            assert briefs[ident]["minimum"][target["key"]] == src["path"] + "::" + src["symbol"]
            prefix = src["path"][:-3].replace("/", ".") + "::" + src["symbol"]
            passed = [
                hashlib.sha256(node.encode()).hexdigest()
                for node, state in contracts[ident]["start_outcomes"].items()
                if node.partition("[")[0] == prefix and state == "passed"
            ]
            assert passed and sorted(passed) == sorted(target["expected_cases"])
    assert [r["case"] for r in frozen["assignments"]][::2] == [r[0] for r in order]
    assert sum(len(x["tests"]) for x in facts.values()) == 35
    assert history.read("sample.json")["excluded"] == 105
    assert len({item["reference"] for item in cases.values()}) == 12
    check_assignments(frozen["assignments"], order)
    for key, side in (
        ("A", "4750dd7e6e41bc8bffa085b092ab168a23c27c2e"),
        ("B", "90e29543bfeea7ca4c21adb1e9ef43c9b4c7362d"),
    ):
        assert frozen["products"][key]["revision"] == side
    assert frozen["products"]["A"]["dependencies"] == frozen["products"]["B"]["dependencies"]
    assert frozen["products"]["A"]["uv_lock"] == frozen["products"]["B"]["uv_lock"]
    print(
        "Repository inputs, normalized A/B facts and frozen counts verified",
        len(frozen["repository"]),
        len(contracts),
        len(before),
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions must be enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private", type=Path)
    args = parser.parse_args()
    check(args.private.resolve() if args.private else None)
