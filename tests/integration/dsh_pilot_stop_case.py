"""Post-trial controls. Synthetic replies only, never resample or modify the closed pilot."""

import json
import os
import re
import symtable
import tempfile
from pathlib import Path

import pytest

from evaluation.development.flash.pilot.billing import measured
from evaluation.development.flash.pilot.host import launch, prepare, seed
from evaluation.development.flash.pilot.recount import load
from evaluation.development.flash.pilot.score import facts, score
from evaluation.development.flash.pilot.tasks import tasks

from . import dsh_pilot_case


def test_recorded_investigation_references(tmp_path):
    """Replay all published tests, plus a second check of name scope via CPython."""
    records = {row["slot"]: row for row in load()}
    seen = []
    for q in tasks()[:11]:
        case = q.case
        assert not case.fix
        ref = facts(tmp_path, case, case.source().encode())
        assert ref == records[q.id + "-G"]["reference"] == records[q.id + "-A"]["reference"]
        if case.syntax:
            scope = symtable.symtable(case.source(), case.path, "exec")
            names = case.symbol.split(".")
            for parent in names[:-1]:
                scope = scope.lookup(parent).get_namespace()
                assert scope.get_type() == "class"
            exists = any(
                sub.get_type() == "function" and sub.get_name() == names[-1]
                for sub in scope.get_children()
            )
            assert exists == (ref["truth"] == "YES")
        seen.append(q.id)
    assert len(records) == 2 * len(seen)


def response(task, variant, n, message):
    case = task.case
    if variant != "skip_read" and n == 1:
        return [("read", {"file_path": case.path})], ""
    if not case.syntax and n == 2:
        return [("run_checks", {})], ""
    if variant == "unparsed":
        return [], "The first delivery is outside the required JSON format."
    if case.syntax:
        cite = f"{case.path}#L1-L{len(case.syntax.splitlines())}"
    else:
        # Change one character of a real, delivered receipt and nothing else.
        text = json.dumps(message["messages"])
        cite = re.findall(r"\[R:[0-9a-f]{16}\]", text)[-1]
        if variant == "bad_receipt":
            cite = cite[:-2] + ("1" if cite[-2] == "0" else "0") + "]"
    answer = case.expected
    if variant in {"skip_read", "wrong_fact"}:
        answer = "NO" if answer == "YES" else "YES"
    return [], json.dumps(dict(entry=case.path, answer=answer, cite=cite))


@pytest.mark.parametrize(
    "qid,arm,variant",
    [
        ("P01", "G", "wrong_fact"),
        ("P09", "G", "unparsed"),
        ("P10", "A", "bad_receipt"),
        ("P10", "A", "valid"),
        ("P11", "G", "skip_read"),
        ("P11", "A", "skip_read"),
        ("P11", "A", "wrong_fact"),
        ("P11", "G", "valid"),
        ("P11", "A", "valid"),
    ],
)
def test_closed_trial_control(monkeypatch, qid, arm, variant):
    task = next(q for q in tasks() if q.id == qid)
    dsh = Path(os.environ["CAIRN_DSH_TEST_BIN"])
    monkeypatch.setattr(
        dsh_pilot_case,
        "answer",
        lambda q, group, n, msg: response(q, variant, n, msg),
    )
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="closed-trial-") as temp:
        root = Path(temp)
        pin = seed(root, task)
        prepared = prepare(root, task, arm, pin, dsh)
        with dsh_pilot_case.script(task, arm) as port:
            run = launch(*prepared, dsh, task, port=port)
        assert run["code"] == 0 and run["recalled"] and not run["timeout"]
        assert run["source"] == task.case.source().encode()
        reference = facts(root, task.case, run["source"])
        assert reference["truth"] == task.case.expected
        row = score(task, run, reference)
    assert not row["hard_violation"] and not row["overflow"]
    assert row["strict"] == (variant == "valid")
    assert row["false_release"] == (qid == "P11" and variant != "valid")
    assert row["bad_citation"] == (variant in {"skip_read", "bad_receipt"})
    assert row["current"] == row["entry"] == (variant != "skip_read")
    assert row["citation"] == (variant in {"valid", "wrong_fact"})
    if variant == "unparsed":
        assert row["reported"] is None
    if qid == "P10":
        assert row["tools"] == {"read": 1, "run_checks": 1}
        assert row["reported"] == "YES"
    calls = measured(run["events"])
    assert len(calls) == 1 + (variant != "skip_read") + bool(task.case.samples)
    disposition = run["evidence"][-1]["disposition"] if arm == "A" else None
    if qid == "P11" and arm == "A":
        # A resolved static question does not certify the assistant's final prose.
        assert disposition == "CHECKED"
    print(
        json.dumps(
            dict(
                synthetic=qid,
                arm=arm,
                variant=variant,
                plan=disposition,
                truth=reference["truth"],
                reported=row["reported"],
                strict=row["strict"],
                bad_citation=row["bad_citation"],
                false_release=row["false_release"],
            )
        )
    )
