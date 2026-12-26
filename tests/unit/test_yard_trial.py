"""Public non-network checks for the longitudinal protocol, quotas and lineage."""

from copy import deepcopy

import pytest

from evaluation.development.flash.construction.trial import base, cases, ledger, runner
from evaluation.development.flash.construction.trial.faults import detects
from evaluation.development.flash.construction.trial.judge import witness
from evaluation.development.flash.construction.trial.tickets import prompt


def sample(arm, previous=0, *, lost=False):
    ev = dict(
        type="request",
        n=1,
        kind="main",
        bytes=100,
        delivered=[],
        begin=1798256400000,
        tools=ledger.tools(arm),
        recall=0 if arm == "N" else 800,
    )
    wire = [dict(n=1, reserve=ledger.CAP, ceiling=previous + ledger.CAP)]
    if lost:
        rest = [dict(type="unsettled", n=1, status=0), dict(type="halt", reason="transport")]
    else:
        rest = [
            dict(
                type="settled",
                n=1,
                status=200,
                elapsed=16,
                why="end_turn",
                model="deepseek-flash",
                usage=dict(input_tokens=20, cache_read_input_tokens=100, output_tokens=1),
            )
        ]
        wire.append(dict(n=1, charge=7800))
    return dict(
        events=[ev, *rest],
        meter=wire,
        elapsed_ms=100,
        setup_ms=10,
        index=None,
        recall=arm != "N",
        output=not lost,
        assessments=0,
        reviews=0,
        code=0,
        timeout=False,
    )


def test_only_six_real_first_request_losses_and_no_overshoot(tmp_path):
    book = ledger.Journal(tmp_path / "journal", "loopback")
    for i, slot in enumerate(ledger.SCHEDULE):
        arm = slot["arm"]
        contract = base.digest([slot["feature"], slot["stage"]])
        if i < 6:
            book.reserve(contract)
            book.settle(sample(arm, book.state["spent"], lost=True), None)
            assert book.state["retry"]
            with pytest.raises(ValueError):
                book.reserve("f" * 64)
        book.reserve(contract)
        book.settle(sample(arm, book.state["spent"]), {"correct": False})
    assert ledger.reconcile(book.rows, complete=True)["spent"] == 6 * ledger.CAP + 72 * 7800
    assert len(book.rows) == 78 and book.state["done"] == 72 and book.state["extras"] == 6
    assert ledger.Journal(book.folder, "loopback").state == book.state
    with pytest.raises(ValueError):
        book.reserve("0" * 64)
    with pytest.raises(ValueError):
        ledger.check_position(17, 25, 6, True, 0)
    for key, value in (
        ("attempt", False),
        ("slot", "swapped"),
        ("previous_nusd", 1),
        ("held", 0),
        ("prior", "d" * 64),
    ):
        altered = deepcopy(book.rows)
        altered[7][key] = value
        with pytest.raises(ValueError):
            ledger.reconcile(altered, complete=True)
    with pytest.raises(ValueError):
        ledger.reconcile(book.rows[:-1], complete=True)
    with pytest.raises(ValueError):
        ledger.reconcile(book.rows[:5] + book.rows[6:], complete=True)


def test_reopen_crash_and_duplicate_retry_fail_closed(tmp_path):
    book = ledger.Journal(tmp_path / "journal", "loopback")
    book.reserve("1" * 64)
    with pytest.raises(ValueError):
        book.reserve("1" * 64)
    with pytest.raises(ValueError):
        ledger.Journal(book.folder, "loopback")
    book.settle(sample("N", lost=True), None)
    book.reserve("1" * 64)
    with pytest.raises(ValueError):
        book.settle(sample("N", ledger.CAP, lost=True), None)
    with pytest.raises(ValueError):
        ledger.Journal(book.folder, "loopback")


def test_only_unanswered_first_is_retryable():
    for kind in ("http", "tool", "sent", "usage", "output", "second"):
        raw = sample("G", lost=True)
        events = raw["events"]
        if kind == "http":
            events[1]["status"] = 503
        if kind == "tool":
            events.insert(0, dict(type="result", name="read"))
        if kind == "sent":
            events[0]["delivered"] = [{"id": "delivered"}]
        if kind == "usage":
            events.insert(1, sample("G")["events"][1])
        if kind == "output":
            raw["output"] = True
        if kind == "second":
            events[0]["n"] = 2
        with pytest.raises(ValueError):
            ledger.inspect(raw, "G", 0)


@pytest.mark.parametrize(
    "case", ["model", "route", "cost", "arm", "skip", "missing", "unknown", "tools", "quota"]
)
def test_reprice_wire_and_reject_foreign_inputs(case):
    raw = sample("B")
    first, last = raw["events"]
    if case == "model":
        last["model"] = "another"
    if case == "route":
        first["kind"] = "compaction"
    if case == "cost":
        last["usage"]["input_tokens"] += 1
    if case == "arm":
        raw["recall"] = False
    if case == "skip":
        first["n"] += 1
    if case == "missing":
        raw["meter"].pop(0)
    if case == "unknown":
        raw["events"].pop()
    if case == "tools":
        first["tools"].append("bash")
    if case == "quota":
        last["usage"]["output_tokens"] = 2049
    with pytest.raises(ValueError):
        ledger.inspect(raw, "B", 0)


def test_last_safe_reservation_and_failure_is_data():
    safe = ledger.LIMIT - ledger.CAP
    assert ledger.inspect(sample("N", safe), "N", safe)["maximum_nusd"] == ledger.LIMIT
    with pytest.raises(ValueError):
        ledger.inspect(sample("N", safe + 1), "N", safe + 1)
    raw = sample("N")
    raw["events"].append(dict(type="halt", reason="quota"))
    raw["code"] = 2
    assert ledger.inspect(raw, "N", 0)["cost_nusd"] == 7800
    assert not runner.finished(raw)


def test_authorized_changes_only_and_chain_must_be_exact():
    before = base.baseline()
    patch = {"app/service/domain.py": "# changed"}
    after = before | {k: v.encode() for k, v in patch.items()}
    row = dict(
        grade=dict(
            edits=list(patch), before=base.tree_hash(before), after=base.tree_hash(after)
        ),
        raw=dict(patch=base.digest(patch)),
    )
    assert runner.restore(row, {"stage": 1}, before, patch) == after
    for wrong in (dict(patch, bogus="bad"), {}, {"app/service/domain.py": "changed again"}):
        with pytest.raises(ValueError):
            runner.restore(row, {"stage": 1}, before, wrong)
    with pytest.raises(ValueError):
        runner.restore(row, {"stage": 1}, after, patch)
    for bad in (
        "../control",
        "app/service/api.py",
        "tests/public/test_minimum.py",
        "tests/step2.json",
        "app/service/../../escape.py",
        "app/rates/z00/r00.py",
        "__main__.py",
        ".git/config",
    ):
        assert not base.writable(bad, 1)


@pytest.mark.parametrize("feature", list(cases.HIDDEN))
def test_tickets_do_not_publish_future_steps_and_witnesses_are_effective(feature):
    from evaluation.development.flash.construction.trial.tickets import TICKETS

    for n in range(1, 5):
        spec = prompt(feature, n)
        assert TICKETS[feature][n - 1] in spec
        for ticket in TICKETS[feature][n:]:
            assert ticket not in spec
        rows = witness(cases.test_bytes(feature, n))
        assert detects(feature, n, rows)
        assert not detects(feature, n, [({"op": "health"}, {"ok": True})])
        assert all(group != [cases.public(feature, n)] for _, group in cases.HIDDEN[feature](n))


@pytest.mark.parametrize(
    "raw",
    [
        b"[]",
        b'{"expected":true}',
        b'[{"request":{"op":"a","op":"b"},"expected":{"a":1}}]',
        b'[{"request":{"op":"race","race":[]},"expected":{"a":1}}]',
        b'[{"request":{"op":"x"},"expected":{"error":"internal"}}]',
    ],
)
def test_no_empty_or_ambiguous_witness(raw):
    with pytest.raises(ValueError):
        witness(raw)


def test_all_signed_positions_are_verified_before_scoring(tmp_path, monkeypatch):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from evaluation.development.flash.construction.trial import protocol, recount

    private = Ed25519PrivateKey.generate()
    monkeypatch.setattr(recount, "RUN_KEY", private.public_key().public_bytes_raw().hex())
    tree = base.tree_hash(base.baseline())
    frozen = dict(
        plan=list(ledger.SCHEDULE),
        model="deepseek-flash",
        baseline=dict(tree=tree),
        tickets={
            f"{k}-{i}": protocol.definition(k, i) for k in cases.HIDDEN for i in range(1, 5)
        },
    )
    entries = []
    journal = ledger.Journal(tmp_path / "journal", "official")
    for i, slot in enumerate(ledger.SCHEDULE):
        arm = slot["arm"]
        h = protocol.contract(frozen, slot)
        if i == 0:
            journal.reserve(h)
            failure = sample(arm, journal.state["spent"], lost=True)
            failure.update(wall_ms=150, prior=tree, exposure=dict(bridge_ms=0))
            row = journal.settle(failure, None)
            entries.append(
                dict(
                    receipt=row,
                    signature=private.sign(base.encode(row).encode()).hex(),
                    patch=None,
                )
            )
        journal.reserve(h)
        raw = sample(arm, journal.state["spent"])
        raw.update(
            prior=tree,
            patch=base.digest({}),
            wall_ms=200,
            exposure=dict(bridge_ms=0),
            index=None if arm == "N" else dict(files=1024, ms=4),
            seed_reused=False,
        )
        grade = dict(
            before=tree,
            after=tree,
            minimum="unknown",
            edits=[],
            mutation="absent",
            ci_ms=5,
            gates=dict(
                finished=False,
                scope=True,
                built=False,
                public=False,
                hidden=False,
                regression=False,
                mutation=False,
            ),
        )
        row = journal.settle(raw, grade)
        entries.append(
            dict(receipt=row, signature=private.sign(base.encode(row).encode()).hex(), patch={})
        )
    rows, results = recount.validated(entries, frozen)
    report = recount.summaries(rows, results)
    assert report["accounting"]["upper_nusd"] == ledger.CAP + 72 * 7800
    assert report["exact_p_B_N"] == 1
    assert report["arms"]["N"]["first_line_bounds"] == [0, 1]
    assert report["arms"]["G"]["first_line_bounds"] == [0, 0]
    assert report["arms"]["N"]["total_ms"] == 24 * 200 + 150
    entries[-1]["receipt"]["grade"]["gates"]["finished"] = True
    with pytest.raises(InvalidSignature):
        recount.validated(entries, frozen)


def test_exact_paired_comparison_uses_six_lines_only():
    from evaluation.development.flash.construction.trial.recount import paired

    assert paired(6, 0) == paired(0, 6) == 0.03125
    assert paired(4, 2) == 0.6875
    assert paired(0, 0) == 1
