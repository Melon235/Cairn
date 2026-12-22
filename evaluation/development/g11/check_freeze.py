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
    verify(ROOT, frozen["repository"])
    contracts = history.read("calibration.json")
    order = history.read("order.json")
    assert set(contracts) == {q for q, _ in order}
    assert len(contracts) == len(order) == 12 and sum(s == "B" for _, s in order) == 6
    for group in "HX":
        arms = [side for task, side in order if task[0] == group]
        assert arms.count("A") == arms.count("B") == 3
    assert {q: history.equivalent(q) for q in contracts} == frozen["equivalent_facts"]
    before = [v for h in contracts.values() for v in h["start_outcomes"].values()]
    assert (len(before), before.count("failure"), before.count("passed")) == (332, 204, 128)
    assert all(
        set(r["start_outcomes"].values()) == {"failure", "passed"} for r in contracts.values()
    )
    cases = {q["id"]: q for q in history.read("cases.json")}
    facts = history.read("facts.json")
    inventory = history.read("minimum.json")
    briefs = history.read("briefs.json")
    locations = history.read("locations.json")
    assert sum(len(v["faults"]) for v in cases.values()) == 37
    assert sum(len(v) for v in inventory.values()) == 56
    assert sum(len(t["expected_cases"]) for v in inventory.values() for t in v) == 67
    for ident, c in cases.items():
        assert c["start"] == contracts[ident]["start"] == facts[ident]["start"]
        assert c["reference"] == contracts[ident]["reference"]
        assert c["selectors"] == contracts[ident]["selectors"]
        assert set(locations[ident]) and all(locations[ident].values())
        tests = contracts[ident]["tests"]
        assert tests["tests/test_g11_" + ident.lower() + ".py"] == sha(
            HERE / "probes" / (ident + ".py")
        )
        controls = contracts[ident]["controls"]
        assert controls.keys() == set(c["faults"]) | {"equivalent"}
        assert not controls["equivalent"] and controls["gap"]
        assert all(
            controls[k] and all("test_g11_" in node for node in controls[k])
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
    check_assignments(frozen["assignments"], order)
    for key, side in (
        ("A", "1301a7397fbc6d50380f03bf15f48f4ffc94b3cc"),
        ("B", "4ce566a814ab38b995c5f2943e9f5137f6cd69fa"),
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
    if private:
        verify(private, frozen["private"])
        print("Retained inputs verified", len(frozen["private"]))
    return frozen


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions must be enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private", type=Path)
    args = parser.parse_args()
    check(args.private.resolve() if args.private else None)
