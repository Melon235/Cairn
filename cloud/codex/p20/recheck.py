"""Investigate unexpected base passes without revising the original scoring rule."""

import ast
import json
import os
import socket
import tempfile
from pathlib import Path

from .blind import judge, oracle, results
from .selection import PATCH, require


def inspect(root, case, indices):
    tree = root / "source"
    oracle.unpack(case, tree)
    test_paths = PATCH.findall(case["checks"])

    def methods():
        found = {}
        for path in test_paths:
            require(path.startswith("tests/"), "Unexpected test patch")
            for node in ast.walk(ast.parse((tree / path).read_bytes())):
                if isinstance(node, ast.ClassDef):
                    for method in node.body:
                        if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            key = (node.name, method.name)
                            found.setdefault(key, []).append(
                                ast.dump(method, include_attributes=False)
                            )
        return found

    before = methods()
    oracle.apply(tree, case["checks"])
    after = methods()
    flags = []
    for i in indices:
        key = tuple(oracle.label(case["failed"][i]).split(".")[-2:])
        require(len(before.get(key, [])) == len(after.get(key, [])) == 1, "Ambiguous test")
        flags.append(before[key] != after[key])
    return flags


def main():
    require(__debug__ and {name for _, name in socket.if_nameindex()} == {"lo"}, "Isolation")
    items = results.recover()
    folder = judge.prepare(items[-1].seal, "audit")
    previous = results.checksum(folder / "header")
    cases = []
    for obs in items:
        path = folder / f"{obs.ordinal:02}.json"
        raw = results.sealed(path)
        pair = json.loads(raw)["pair"]
        require(
            raw
            == results.encode(
                dict(n=obs.ordinal, observation=obs.seal, previous=previous, pair=pair)
            ),
            "Assessment drift",
        )
        previous = results.digest(raw)
        if judge.verify(pair, obs.case) == "NO_REPRODUCTION":
            cases.append((obs, pair))
    require(results.sealed(folder / "complete") == previous.encode(), "Unsealed results")
    require(len(cases) == 1 and cases[0][0].ordinal == 21, "Unexpected postmortem input")
    for obs, pair in cases:
        case = obs.case
        expected = pair["old"]["events"][: len(case["failed"])]
        with tempfile.TemporaryDirectory() as tmp:
            changed = inspect(Path(tmp), case, range(len(expected)))
        print("METHODS", obs.ordinal, "changed", changed, "baseline", expected, flush=True)
        # Select the predeclared second defect alone with the same original controls.
        # No replacement, no new labels and no feedback to either reader.
        for i, event in enumerate(expected):
            if event != "PASS":
                continue
            subset = {**case, "failed": [case["failed"][i]]}
            with tempfile.TemporaryDirectory() as tmp:
                fresh = oracle.exercise(Path(tmp), subset, False)
            require(
                fresh["phase"] == "RAN"
                and not fresh["extra"]
                and all(fresh[k] == pair["old"][k] for k in ("tests", "wheel")),
                "Unpaired replay",
            )
            print("BASE_ONLY", obs.ordinal, i + 1, fresh["exit"], fresh["events"], flush=True)
            require(
                fresh["events"] == ["PASS"] * (1 + len(case["controls"])) and not fresh["exit"],
                "Order sensitivity observed",
            )
    print("REPRODUCED_BASE_PASS")


if __name__ == "__main__":
    os.umask(0o077)
    main()
