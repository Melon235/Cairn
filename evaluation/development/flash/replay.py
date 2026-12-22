"""E08/E10 calibration. All git input is immutable, no historical code runs."""

import ast
import json
from collections import Counter
from itertools import pairwise
from pathlib import Path

from cairn.claim_checks import in_version
from cairn.claim_dependencies import Sources, decide_refresh
from cairn.claims import Inventory
from cairn.git import check_oid, git

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
G1 = "da4e3daa98df4916fc369b126d074ac0627724cd"


def declared(tree):
    module = ast.parse(git(REPO, "show", check_oid(tree) + ":tests/integration/test_mcp.py"))
    comparisons = [
        node.test
        for node in ast.walk(module)
        if isinstance(node, ast.Assert)
        and isinstance(node.test, ast.Compare)
        and ast.unparse(node.test.left) == "set(tools)"
    ]
    assert len(comparisons) == 1
    expected = comparisons[0].comparators[0]
    assert isinstance(expected, ast.Set) and all(
        isinstance(i, ast.Constant) for i in expected.elts
    )
    return tuple(sorted(ast.literal_eval(expected)))


def run():
    rows = json.loads((HERE / "inventory.json").read_bytes())
    revs = [check_oid(r["revision"]) for r in rows]
    assert (
        git(REPO, "rev-list", "--reverse", "--first-parent", revs[0] + "^.." + revs[-1])
        .decode()
        .split()
        == revs
    )
    projections = {}
    results = Counter()
    requirements = [
        Inventory(
            key="legacy",
            predicate="tool_set_equals",
            subject="TOOLS",
            probe_group="inventory",
            expected=declared(revs[0]),
            valid_until=G1,
            modality="SHOULD",
        ),
        Inventory(
            key="current",
            predicate="tool_set_equals",
            subject="TOOLS",
            probe_group="inventory",
            expected=declared(G1),
            valid_from=G1,
            modality="SHOULD",
        ),
    ]
    source = None
    for row in rows:
        commit = row["revision"]
        (wanted,) = [x for x in requirements if in_version(REPO, commit, x)]
        assert tuple(row["tools"]) == declared(commit) == wanted.expected
        results[wanted.key] += 1
        tree = check_oid(row["tree"])
        assert git(REPO, "rev-parse", commit + ":src/cairn").decode().strip() == tree
        if tree not in projections:
            source = Sources(
                lambda path, revision=commit: git(REPO, "show", revision + ":" + path),
                ("src/cairn",),
                prior=source,
            )
            projections[tree] = {
                name: source.projection(
                    "src/cairn/server.py", None if name == "tools" else name
                )
                for name in ("tools", *row["schemas"])
            }
    failures = []
    decisions = []
    for before, after in pairwise(rows):
        for name in ("tools", *before["schemas"]):
            change = decide_refresh(
                projections[before["tree"]][name], projections[after["tree"]][name]
            )
            changed = (
                before["tools"] != after["tools"]
                if name == "tools"
                else before["schemas"][name] != after["schemas"][name]
            )
            if change == "UNKNOWN":
                results["unknown"] += 1
            triggered = change in ("UNKNOWN", "RECHECK")
            decisions.append(
                dict(
                    before=before["revision"],
                    after=after["revision"],
                    facet=name,
                    actual_changed=changed,
                    refresh=change,
                )
            )
            results[
                ("T" if changed == triggered and change != "UNKNOWN" else "F")
                + ("P" if triggered else "N")
            ] += 1
            if changed and (not triggered or change == "UNKNOWN"):
                failures.append((name, after["revision"]))
    print(json.dumps(dict(results), sort_keys=True))
    assert not failures, failures
    assert results["legacy"] == 12 and results["current"] == 94
    assert (
        results["TP"] == 5 and results["FP"] <= 41 and results["FN"] == results["unknown"] == 0
    )
    assert results["TN"] + results["FP"] == 415
    return decisions


if __name__ == "__main__":
    import argparse

    args = argparse.ArgumentParser()
    args.add_argument("--details", type=Path)
    options = args.parse_args()
    checks = run()
    if options.details:
        with options.details.open("x", encoding="utf-8") as f:
            for row in checks:
                print(json.dumps(row, sort_keys=True), file=f)
