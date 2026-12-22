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
    assert (len(before), before.count("failure"), before.count("passed")) == (553, 379, 174)
    assert all(
        set(r["start_outcomes"].values()) == {"failure", "passed"} for r in contracts.values()
    )
    checks = {k: len(v) for row in contracts.values() for k, v in row["controls"].items()}
    assert checks == {
        "slot_drift": 1,
        "oversized_page": 1,
        "ignore_confound": 14,
        "no_append_lock": 1,
        "ignore_deletions": 1,
        "first_instead_of_final": 3,
        "no_ledger_lock": 1,
        "ignore_instance": 1,
        "ignore_ttl": 6,
        "flat_lists": 1,
        "duplicate_row": 1,
        "stale_marker": 18,
        "lexical_tie": 1,
        "stable_sort": 0,
        "no_retry": 7,
    }
    assert sum(v > 0 for v in checks.values()) == 14
    check_assignments(frozen["assignments"], order)
    for key, side in (
        ("A", "9b8ea45b8a35e35056ee9eaf3b69b641ba9816dd"),
        ("B", "be44d909e1a8a858ce0e22ea0cc7bc2e68886f37"),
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
