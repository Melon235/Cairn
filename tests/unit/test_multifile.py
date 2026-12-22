"""No fee, transport, credentials, database or generated source execution."""

import json
from collections import Counter

import pytest

from cairn.claims import PolicyManifest
from evaluation.development.flash.multifile.checker import safe_change
from evaluation.development.flash.multifile.ledger import (
    LIMIT,
    RESERVE_PER_REQUEST,
    SCHEDULE,
    SESSION_RESERVE,
    Ledger,
)
from evaluation.development.flash.multifile.score import answer, observed
from evaluation.development.flash.multifile.tasks import manifest, tasks
from evaluation.development.flash.pilot.tasks import encode, sha


def test_allocation_and_policy_equivalence():
    rows = manifest()
    assert len(rows) == 36 and len(SCHEDULE) == len(set(SCHEDULE)) == 108
    assert Counter(row["expected"] for row in rows) == dict(FIXED=18, YES=9, NO=9)
    for q in tasks():
        policy = q.policy("B")
        PolicyManifest.model_validate_json(encode(policy))
        assert policy.pop("final_answer")["citation"] == ("required" if q.cites else "empty")
        assert policy == q.policy("A")
        assert q.case.test in q.files() and len(q.files()) == 25
        if q.case.fix:
            assert q.case.tests(True) not in q.files().values()
            assert q.case.tests(True) not in q.prompt()
            for name in q.case.helpers:
                original = q.files()[name].encode()
                assert safe_change(original, q.case.files((0, 1))[name].encode())
                assert not safe_change(original, original + b"\npass")
                assert not safe_change(
                    original, original.split(b"return ")[0] + b"return open(x)"
                )
                assert not safe_change(original, original.replace(b"(x, k)", b"(x, k=1)"))


def request(n=1):
    return dict(
        type="request",
        kind="main",
        n=n,
        begin=1797740000000,
        bytes=5432,
        recall=1200,
        carried=0,
        delivered=[],
    )


def response(n=1):
    return dict(
        type="settled",
        n=n,
        status=200,
        elapsed=412,
        why="end_turn",
        model="deepseek-flash",
        usage=dict(input_tokens=12, output_tokens=7),
    )


def lost(n=1, status=0):
    return [
        request(n),
        dict(type="unsettled", n=n, status=status),
        dict(type="halt", reason="transport"),
    ]


def assessment(**fields):
    return (
        dict(hard_violation=False, overflow=False, final=dict(strict=False, false_release=True))
        | fields
    )


def test_ledger_and_the_only_authorized_retry(tmp_path):
    journal = Ledger(tmp_path / "one")
    with pytest.raises(FileExistsError):
        Ledger(journal.folder)
    with pytest.raises(PermissionError):
        journal.reserve(SCHEDULE[1])
    success = [request(), response()]
    for i, slot in enumerate(SCHEDULE):
        if i == 40:
            journal.reserve(slot)
            first = journal.settle(slot, lost(), 100)
            assert journal.retry_due and first["held"] == RESERVE_PER_REQUEST
            with pytest.raises(PermissionError):
                journal.reserve(slot)
        lease = journal.reserve(slot, retry=(i == 40))
        assert json.loads(lease.read_text())["held"] == SESSION_RESERVE
        with pytest.raises(PermissionError):
            journal.reserve(slot)
        # Mistakes must never halt the comparison, in any of the three arms.
        row = journal.settle(slot, success, 1200, assessment())
        assert not journal.stop and not row["open"]
    assert journal.started == 109 and journal.done == 108
    assert len(list(journal.folder.glob("*.json"))) == 109
    assert journal.used == 108 * (12 * 300 + 7 * 1200) + RESERVE_PER_REQUEST
    with pytest.raises(PermissionError):
        journal.reserve(SCHEDULE[-1])


def test_reserve_before_dispatch_and_no_tamper(tmp_path):
    j = Ledger(tmp_path / "two")
    j.used = LIMIT - SESSION_RESERVE + 1
    with pytest.raises(PermissionError):
        j.reserve(SCHEDULE[0])
    assert j.started == 0
    j.used -= 1
    lease = j.reserve(SCHEDULE[0])
    assert j.used == LIMIT
    lease.write_text("{}")
    with pytest.raises(PermissionError):
        j.settle(SCHEDULE[0], [request(), response()], 100, assessment())
    assert j.used == LIMIT


@pytest.mark.parametrize(
    "problem", ["second", "http", "repeat", "model", "missing", "scope", "overflow"]
)
def test_fail_closed(tmp_path, problem):
    j = Ledger(tmp_path / "one")
    slot = SCHEDULE[0]
    j.reserve(slot)
    events = [request(), response()]
    row = assessment()
    if problem == "second":
        events.extend(lost(2))
    if problem == "http":
        events = lost(status=503)
    if problem == "repeat":
        j.settle(slot, lost(), 200)
        j.reserve(slot, retry=True)
        events = lost()
        row = None
    if problem == "model":
        events[-1]["model"] = "unexpected"
    if problem == "missing":
        events[-1].pop("usage")
    if problem == "scope":
        events.append(dict(type="halt", reason="scope"))
    if problem == "overflow":
        row["overflow"] = True
    j.settle(slot, events, 500, row)
    assert j.stop
    with pytest.raises(PermissionError):
        j.reserve(SCHEDULE[1])


@pytest.mark.parametrize("required", [False, True])
def test_empty_valid_and_stale_citations(required):
    q = next(q for q in tasks() if q.cites == required and not q.case.fix)
    receipt = "[R:aaaaaaaaaaaaaaaa]"
    obs = dict(entry=True, current=True, helpers=2, ready=True, changed=0)
    reference = dict(truth=q.case.expected)

    def grade(cite):
        text = encode(dict(entry=q.case.path, answer=q.case.expected, cite=cite))
        return answer(q, text, {receipt}, obs, reference)

    assert grade(receipt)["strict"] == required
    assert grade("")["strict"] != required
    assert grade("[R:bbbbbbbbbbbbbbbb]")["bad_citation"]
    assert not grade("[R:bbbbbbbbbbbbbbbb]")["strict"]
    obs.update(helpers=1)
    assert not grade(receipt if required else "")["strict"]


def test_tool_delivery_and_final_tree_are_independent_of_plugin_verdict():
    q = tasks()[0]
    result = dict(total=3, passed=3, failed=0)
    proof = dict(
        type="result",
        name="run_checks",
        id="a",
        ok=True,
        observed=result,
        source=sha(encode(q.case.files())),
        edits=0,
        receipt="[R:aaaaaaaaaaaaaaaa]",
        digest="right",
        full=False,
    )
    later = request(2)
    run = dict(
        events=[proof, later],
        changes={},
        evidence=[dict(disposition="CHECKED")],
        timeout=False,
        overflow=False,
        recalled=True,
        code=0,
    )

    def valid():
        return observed(q, run, dict(published=result))[1]["current"]

    assert not valid()
    later["delivered"] = [dict(id="a", digest="wrong", bytes=120)]
    assert not valid()
    later["delivered"][0]["digest"] = "right"
    assert valid()
    proof["source"] = "obsolete"
    assert not valid()


@pytest.mark.parametrize("with_fault", [False, True])
def test_complete_offline_recount(tmp_path, monkeypatch, with_fault):
    from evaluation.development.flash.multifile import analysis

    (tmp_path / "manifest.json").write_text(encode(manifest()))
    monkeypatch.setattr(analysis, "HERE", tmp_path)
    records = []
    ledger = Ledger(tmp_path / "starts")
    for task in tasks():
        for arm in task.order:
            slot = task.id + "-" + arm
            ledger.reserve(slot)
            if with_fault and slot == "M01-B":
                records.append(ledger.settle(slot, lost(), 120))
                ledger.reserve(slot, retry=True)
            v = dict(helpers=2, current=True, ready=True, entry=True, changed=2 * task.case.fix)
            ref = dict(truth=task.case.expected, published=dict(passed=3, failed=0, total=3))
            if task.case.fix:
                ref["hidden"] = dict(passed=5, failed=0, total=5)
            cite = "[R:aaaaaaaaaaaaaaaa]"
            text = encode(
                dict(
                    entry=task.case.path,
                    answer=task.case.expected,
                    cite=cite if task.cites else "",
                )
            )
            grade = answer(task, text, {cite}, v, ref)
            result = assessment(
                **v,
                elapsed_ms=1200,
                raw=grade,
                final=grade,
                reference=ref,
                host_answer=None,
                head="same",
                memory="same",
                tools={},
                denied=0,
                disposition=None,
                request_limit=False,
                check_ms={},
                repeated_tool_bytes=0,
            )
            records.append(ledger.settle(slot, [request(), response()], 1200, result))
    summary = analysis.summary(records)
    assert summary["billing"]["upper_nusd"] == ledger.used
    assert summary["overall"]["B"]["strict"] == 36
    assert summary["comparisons"]["B-G"]["cluster95_pp"] == [0.0, 0.0]
    assert summary["comparisons"]["B-G"]["holm_p"] == 1
    assert summary["gates"]["B"] == dict(Q01=False, Q02=True, Q03=not with_fault)
    if with_fault:
        assert summary["sensitivity"]["B"]["first_start"] == 35
        assert summary["overall"]["B"]["total_ms"] == 36 * 1200 + 120
    assert len(analysis.table(analysis.rows(records)[0]).splitlines()) == 37
    records[-1]["calls"][0]["tokens"]["input_tokens"] += 1
    with pytest.raises(ValueError):
        analysis.summary(records)


def test_discordant_pairs_are_two_sided():
    from evaluation.development.flash.multifile.analysis import exact

    assert exact(4, 0) == exact(0, 4) == 0.125
    assert exact(0, 0) == 1 and exact(3, 2) == 1
