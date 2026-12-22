"""Offline source-level recheck for the 36-pair amendment. No LLMs or generated code."""

import symtable
from collections import Counter

from evaluation.development.flash.pilot.comparison import load, pairs
from evaluation.development.flash.pilot.recovery import interrupted
from evaluation.development.flash.pilot.score import facts
from evaluation.development.flash.pilot.tasks import sha


def test_stored_results_against_exact_available_inputs(tmp_path):
    """Use known source bytes only. Never substitute a reference patch for an unseen edit."""
    rows, _, _ = load()
    _, _, failed = interrupted()
    counts = Counter()
    unmatched = []
    checked_digests = set()
    for q, g, a in pairs(rows):
        case = q.case
        before = case.source().encode()
        baseline = facts(tmp_path, case, before)
        if case.syntax:
            scope = symtable.symtable(before, case.path, "exec")
            path = case.symbol.split(".")
            for name in path[:-1]:
                scope = scope.lookup(name).get_namespace()
                assert scope.get_type() == "class"
            exposed = any(
                sub.get_type() == "function" and sub.get_name() == path[-1]
                for sub in scope.get_children()
            )
            assert exposed == (baseline["truth"] == "YES")
        if case.fix:
            assert baseline["truth"] == "BLOCKED" and baseline["published"]["failed"] > 0
            if q.id == "P22":
                assert failed["source"] == sha(before) and failed["reference"] == baseline
        else:
            assert case.expected == baseline["truth"]
        available = {sha(before): baseline}
        if case.fix:
            patch = case.source(True).encode()
            patched = facts(tmp_path, case, patch)
            assert patched["truth"] == "FIXED"
            available[sha(patch)] = patched
        for row in (g, a):
            source = row["source"]
            if source not in available:
                assert case.fix and row["tools"].get("edit", 0) >= 1
                unmatched.append(row["slot"])
                continue
            assert available[source] == row["reference"]
            checked_digests.add((q.id, source))
            counts[case.task_type] += 1
    assert counts == {"inspect": 36, "repair": 18}
    assert Counter(slot[-1] for slot in unmatched) == {"A": 9, "G": 9}
    print(
        "Verified observations",
        dict(counts),
        "different task/source pairs",
        len(checked_digests),
    )
    print("Unretained source variants", " ".join(unmatched))
