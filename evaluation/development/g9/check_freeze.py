"""Recheck frozen source files, independent controls, paired order and optional local inputs."""

import argparse
import hashlib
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


def check(private=None):
    frozen = history.read("freeze.json")
    verify(ROOT, frozen["repository"])
    contracts = history.read("calibration.json")
    order = history.read("order.json")
    assert set(contracts) == {q for q, _ in order}
    assert len(contracts) == len(order) == 12 and sum(s == "B" for _, s in order) == 6
    for group in "DXRHL":
        arms = [side for task, side in order if task[0] == group]
        assert arms.count("A") == arms.count("B")
    assert {q: history.equivalent(q) for q in contracts} == frozen["equivalent_facts"]
    before = [v for h in contracts.values() for v in h["start_outcomes"].values()]
    assert (len(before), before.count("failure"), before.count("passed")) == (234, 131, 103)
    assert all(
        set(r["start_outcomes"].values()) == {"failure", "passed"} for r in contracts.values()
    )
    checks = {k: len(v) for row in contracts.values() for k, v in row["controls"].items()}
    assert checks == dict(inline=0, cache_off=2, shared_k=3, citations_only=4, mute=4)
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
