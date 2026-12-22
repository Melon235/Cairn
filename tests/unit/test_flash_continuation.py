"""Offline tests only. Exercise the new policy with the exact original prefix."""

import json

import pytest

from evaluation.development.flash.pilot import amendment, run
from evaluation.development.flash.pilot.amendment import Continuation
from evaluation.development.flash.pilot.billing import LIMIT, SESSION_RESERVE, SLOTS, store
from evaluation.development.flash.pilot.recount import RESULTS, load
from evaluation.development.flash.pilot.report import summarize


@pytest.fixture
def prefix(tmp_path):
    directory = tmp_path / "prefix"
    directory.mkdir(mode=0o700)
    meta = json.loads((RESULTS / "run.json").read_bytes())
    keys = ("candidate", "manifest", "protocol", "clearance", "transport", "unit")
    store(directory / "run.json", {k: meta[k] for k in keys})
    for row in load():
        store(directory / (row["slot"] + ".json"), row)
    return directory


def observed():
    return [
        dict(
            type="request",
            n=1,
            kind="main",
            begin=1797746400000,
            bytes=10,
            recall=1,
            carried=0,
            delivered=[],
        ),
        dict(
            type="settled",
            n=1,
            elapsed=1,
            status=200,
            model="deepseek-flash",
            why="end_turn",
            usage=dict(input_tokens=1, output_tokens=1),
        ),
    ]


def failure(slot):
    return dict(
        slot=slot,
        false_release=True,
        strict=False,
        hard_violation=False,
        overflow=False,
        timeout=False,
        reference={"truth": "NO"},
        entry=False,
        citation=False,
        bad_citation=True,
        elapsed_ms=1,
        repeated_tool_bytes=0,
        memory="fixture",
        head="same",
    )


def test_all_fifty_slots_grade_wrong_yes_without_halting_in_either_arm(prefix):
    original = {p: p.read_bytes() for p in prefix.iterdir()}
    j = Continuation(prefix)
    assert j.started == 22 and j.used == 10_515_444
    assert j.records() == load()
    assert len(amendment.remaining_tasks()) == 25
    with pytest.raises(FileExistsError):
        Continuation(prefix)
    for repeat in [*SLOTS[:22], "P12-G", "P36-G"]:
        with pytest.raises(PermissionError):
            j.reserve(repeat)
    for number, slot in enumerate(SLOTS[22:], 23):
        request = j.reserve(slot)
        assert json.loads(request.read_bytes())["attempt"] == number
        assert j.used == 10_515_444 + (number - 23) * 1500 + SESSION_RESERVE
        j.settle(failure(slot), observed())
        assert not j.stopped
        assert json.loads(request.read_bytes())["false_release"]
    with pytest.raises(PermissionError):
        j.reserve("P36-G")
    assert j.used == 10_515_444 + 50 * 1500
    result = summarize(j.records())
    assert result["started"] == result["reconciled"] == 72
    assert result["reconciled_calls"] == 108
    assert result["arms"]["A"]["false_release"] == 25
    assert result["arms"]["G"]["false_release"] == 26
    assert result["thresholds"]["Q01"] is False
    assert original == {p: p.read_bytes() for p in prefix.iterdir()}


@pytest.mark.parametrize(
    "reason",
    [
        "scope",
        "payload",
        "transport",
        "budget",
        "overflow",
        "hard_violation",
        "timeout",
        "incomplete_reference",
        "missing_usage",
        "other_model",
    ],
)
def test_wrong_yes_cannot_mask_a_hard_stop(prefix, reason):
    j = Continuation(prefix)
    j.reserve(SLOTS[22])
    row, events = failure(SLOTS[22]), observed()
    if reason in {"overflow", "hard_violation", "timeout"}:
        row[reason] = True
    elif reason == "missing_usage":
        events.pop()
    elif reason == "other_model":
        events[-1]["model"] = "other"
    elif reason == "incomplete_reference":
        row["reference"]["hidden"] = None
    else:
        events.append(dict(type="halt", reason=reason))
    j.settle(row, events)
    assert j.stopped
    if reason in {"other_model", "missing_usage"}:
        assert j.used == 10_515_444 + SESSION_RESERVE
        assert summarize(j.records())["missing_settlements"] == ["P12-A"]
    with pytest.raises(PermissionError):
        j.reserve(SLOTS[23])


def test_combined_cap_checked_before_spending(prefix):
    j = Continuation(prefix)
    j.used = LIMIT - SESSION_RESERVE + 1
    with pytest.raises(PermissionError):
        j.reserve(SLOTS[22])
    assert j.started == 22 and not (j.folder / "P12-A.json").exists()


@pytest.mark.parametrize("alter", ["slot", "metadata", "extra"])
def test_no_continuation_with_changed_or_extended_prefix(prefix, alter):
    if alter == "slot":
        (prefix / "P11-G.json").write_text("{}")
    elif alter == "metadata":
        (prefix / "run.json").write_text("{}")
    else:
        (prefix / "P12-A.json").write_text("{}")
    with pytest.raises(ValueError):
        Continuation(prefix)
    assert not (prefix.parent / amendment.FOLDER).exists()


def test_diagnostic_output_contains_no_untrusted_text_or_receipt():
    result = dict(
        events=[dict(type="result", name="read", ok=True, text="private")],
        evidence=[dict(event="delivery", disposition="private")],
        answer='{"entry":"app/x.py","answer":"YES","cite":"[R:private]"}',
        code=0,
        recalled=True,
    )
    row = run.diagnostics("P12-A", result)
    assert "private" not in json.dumps(row)
    assert row["disposition"] is None and row["cite_form"] == "R"
    assert row["tool_results"] == [["read", True]]


def test_new_start_for_original_and_closed_extension_rejected(prefix, monkeypatch):
    monkeypatch.setattr(run, "EXTENSION_CLOSED", True)
    monkeypatch.delenv("CAIRN_DSN", raising=False)
    with pytest.raises(PermissionError, match="Closed extension"):
        run.continue_trial(prefix)
    assert not (prefix.parent / amendment.FOLDER).exists()


@pytest.mark.parametrize("retry", [False, True])
def test_whole_controller_only_dispatches_remaining_slots(tmp_path, prefix, monkeypatch, retry):
    """All host functions are stubbed and no model can be contacted."""
    from evaluation.development.flash.pilot import recovery

    dispatch = run.retry_once if retry else run.continue_trial
    folder = recovery.FOLDER if retry else amendment.FOLDER
    expected = list(SLOTS[42 if retry else 22 :])
    binding = tmp_path / ".credentials.yaml"
    binding.write_text("dummy")
    binding.chmod(0o600)
    monkeypatch.setenv("CAIRN_DSH_TEST_BIN", "/no/such/host")
    monkeypatch.setenv("CAIRN_DSN", "postgresql://127.0.0.1/cairn_flash")
    monkeypatch.setenv("DSH_HOME", str(tmp_path))
    monkeypatch.setattr(run, "preflight", lambda: "offline")
    monkeypatch.setattr(run, "seed", lambda root, task: "synthetic")
    monkeypatch.setattr(run, "prepare", lambda root, q, arm, *args, **kwargs: (arm,))
    monkeypatch.setattr(run, "facts", lambda root, case, body: {"truth": case.expected})
    seen = []

    def fake(arm, dsh, task, *, lease):
        row = json.loads(lease.read_bytes())
        assert row["slot"] == task.id + "-" + arm
        assert row["attempt"] == len(seen) + (44 if retry else 23)
        seen.append(row["slot"])
        return dict(
            events=observed(),
            source=task.case.source().encode(),
            recalled=True,
            overflow=False,
            elapsed=1,
            answer=json.dumps(dict(answer=task.case.expected, entry=task.case.path, cite="")),
            evidence=[],
            code=0,
            timeout=False,
            memory="synthetic",
            head="pair",
        )

    monkeypatch.setattr(run, "launch", fake)
    monkeypatch.setattr(run, "RECOVERY_CLOSED" if retry else "EXTENSION_CLOSED", False)
    result = dispatch(prefix)
    assert seen == expected and result["complete"]
    assert result["reconciled_calls"] == (124 if retry else 58) + len(expected)
    assert len(list((prefix.parent / folder).glob("*.diagnostic.json"))) == len(expected)
    with pytest.raises(FileExistsError):
        dispatch(prefix)
    assert seen == expected


def test_retry_preserves_bound_and_every_attempt_number(prefix):
    from evaluation.development.flash.pilot.recovery import Recovery, interrupted, schedule

    rows, details, fault = interrupted()
    j = Recovery(prefix)
    assert j.prefix == rows and len(rows) == 42 and len(details) == 20
    assert not fault["accounted"] and fault["slot"] == "P22-A"
    assert j.attempted == 43 and j.used == 809_328_180
    assert len(schedule()) == 15 and schedule()[0].id == "P22"
    assert j.records() == rows
    with pytest.raises(FileExistsError):
        Recovery(prefix)
    for invalid in ("P01-G", "P12-A", "P21-A", "P22-G", "P36-G"):
        with pytest.raises(PermissionError):
            j.reserve(invalid)
    for idx, slot in enumerate(SLOTS[42:], 44):
        lease = j.reserve(slot)
        saved = json.loads(lease.read_bytes())
        assert saved["attempt"] == idx and saved["position"] == idx - 1
        assert j.used == 809_328_180 + SESSION_RESERVE + 1500 * (idx - 44)
        assert j.used <= LIMIT
        j.settle(failure(slot), observed())
        assert not j.stopped and j.attempted == idx
    assert j.attempted == 73 and len(j.records()) == 72
    assert j.used == 809_328_180 + 30 * 1500
    assert summarize(j.records())["reconciled_calls"] == 124 + 30
    with pytest.raises(PermissionError):
        j.reserve("P22-A")


def test_no_second_retry_if_transport_fails_again(prefix):
    from evaluation.development.flash.pilot.recovery import Recovery

    j = Recovery(prefix)
    j.reserve("P22-A")
    j.settle(failure("P22-A"), observed()[:1])
    assert j.stopped and j.used == 809_328_180 + SESSION_RESERVE
    with pytest.raises(PermissionError):
        j.reserve("P22-G")
    with pytest.raises(PermissionError):
        j.reserve("P22-A")


def test_bound_for_interrupted_attempt_is_never_freed(prefix):
    from evaluation.development.flash.pilot.recovery import Recovery

    j = Recovery(prefix)
    j.used = LIMIT - SESSION_RESERVE + 1
    with pytest.raises(PermissionError):
        j.reserve("P22-A")
    assert j.attempted == 43
    with pytest.raises(ValueError, match="cumulative ledger"):
        j.records()


def test_retry_guard_precedes_credentials(prefix, monkeypatch):
    monkeypatch.setattr(run, "RECOVERY_CLOSED", True)
    monkeypatch.delenv("CAIRN_DSN", raising=False)
    with pytest.raises(PermissionError, match="already consumed"):
        run.retry_once(prefix)
