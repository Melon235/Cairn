"""A declaration or a successful later product gate earns no memory or verifier credit."""

import pytest
from pydantic import ValidationError

from cairn.errors import CairnError
from cairn.safety import sha
from cairn_continuity.use import Check, Detail, Edit, Exposure, Grade, Read, Run, Trace, assess


def h(n):
    return sha(str(n).encode())


LEAD = Exposure(request=h(1), evidence=h(2), snapshot=h(3), path=h(4), source=h(5))
DETAIL = Detail(evidence=h(2), snapshot=h(3), response=h(6))
READ = Read(path=h(4), source=h(5), snapshot=h(3), response=h(7))
EDIT = Edit(path=h(4), before=h(5), after=h(8), artifact=h(9), response=h(10))
CHECK = Check(artifact=h(9), passed=False, response=h(11))
CHANGE = Edit(path=h(4), before=h(8), after=h(12), artifact=h(13), response=h(14))
PASS = Check(artifact=h(13), passed=True, response=h(15))
FLOW = (LEAD, DETAIL, READ, EDIT, CHECK, CHANGE, PASS)


def make(events, arm="B"):
    trace = Trace(run=Run(session=h(0), material=h(23), arm=arm, snapshot=h(3)))
    for event in events:
        trace = trace.append(event)
    return trace


def observe(*events, delivery=None, arm="B"):
    trace = make(events, arm)
    return assess(trace, trace.seal(), delivery)


def test_independent_grade_is_bound_to_the_last_bytes():
    trace = make(FLOW)
    tag = trace.seal()
    verdict = assess(trace, tag, h(13), grade=Grade(trace=tag, artifact=h(13), passed=False))
    assert verdict.shown and verdict.detailed and verdict.followed and verdict.edited
    assert verdict.revised and verdict.corrected and verdict.verified and verdict.checks == 2
    assert not verdict.stale and verdict.accepted is False
    for anchor, body in [(tag, h(9)), (h(42), h(13))]:
        with pytest.raises(CairnError):
            assess(trace, tag, h(13), grade=Grade(trace=anchor, artifact=body, passed=True))
    assert assess(trace, tag, h(13)).accepted is None


@pytest.mark.parametrize("i", [0, 1, 2, 3, 4])
def test_partial_paths(i):
    result = observe(*FLOW[:i], delivery=h(9) if i == 4 else None, arm="G")
    assert [result.shown, result.detailed, result.followed, result.edited] == [
        i > n for n in range(4)
    ]
    assert not result.verified and result.accepted is None


def test_detail_must_precede_matching_read_and_edit():
    for events in [
        (LEAD, READ, DETAIL, EDIT),
        (LEAD, DETAIL, READ.model_copy(update={"path": h(31)}), EDIT),
        (LEAD, READ, EDIT),
        (LEAD, DETAIL, READ, EDIT.model_copy(update={"path": h(53)})),
    ]:
        assert not observe(*events, delivery=h(9)).edited


@pytest.mark.parametrize(
    "events,arm",
    [
        ((LEAD,), "N"),
        ((LEAD,), "V"),
        ((DETAIL,), "G"),
        ((CHECK,), "B"),
        ((EDIT, CHECK), "G"),
        ((LEAD, LEAD), "B"),
        ((LEAD, DETAIL, DETAIL), "G"),
        ((READ, READ), "B"),
        ((LEAD, DETAIL.model_copy(update={"evidence": h(88)})), "B"),
        ((LEAD, DETAIL, READ.model_copy(update={"source": h(80)})), "B"),
        ((LEAD, DETAIL, READ.model_copy(update={"snapshot": h(64)})), "B"),
        ((READ, EDIT.model_copy(update={"before": h(74)})), "G"),
        ((EDIT, CHECK, CHECK.model_copy(update={"response": h(82)})), "V"),
        ((EDIT, CHANGE, CHECK), "V"),
        ((EDIT, CHECK, CHANGE, READ), "B"),
    ],
)
def test_wrong_scope_replay_and_stale_evidence(events, arm):
    current = next((e.artifact for e in reversed(events) if isinstance(e, Edit)), None)
    with pytest.raises(CairnError):
        observe(*events, delivery=current, arm=arm)


def test_edits_invalidate_check_even_if_bytes_are_reverted():
    green = CHECK.model_copy(update={"passed": True})
    revised = observe(EDIT, CHECK, CHANGE, delivery=h(13), arm="V")
    assert revised.revised and revised.stale and not revised.corrected and not revised.verified
    back = EDIT.model_copy(update={"before": h(12), "response": h(90)})
    result = observe(EDIT, green, CHANGE, back, delivery=h(9), arm="V")
    assert not result.verified and result.stale and not result.corrected
    assert observe(EDIT, CHECK, CHANGE, PASS, delivery=h(13), arm="V").corrected


@pytest.mark.parametrize(
    "mutation", ["drop", "replace", "swap", "rebind", "append", "artifact"]
)
def test_host_seal_detects_loss_and_substitution(mutation):
    trace = make(FLOW)
    frames = list(trace.frames)
    run = trace.run
    if mutation == "drop":
        frames.pop(1)
    elif mutation == "replace":
        frames[0] = frames[0].model_copy(
            update={"event": LEAD.model_copy(update={"path": h(35)})}
        )
    elif mutation == "swap":
        frames[1], frames[2] = frames[2], frames[1]
    elif mutation == "rebind":
        run = run.model_copy(update={"session": h(22)})
    elif mutation == "append":
        frames.append(frames[-1])
    mutated = Trace(run=run, frames=tuple(frames))
    with pytest.raises(CairnError):
        assess(mutated, trace.seal(), h(9 if mutation == "artifact" else 13))


def test_no_partial_scalar_or_string_coercion():
    with pytest.raises(ValidationError):
        Check(artifact=h(8), passed="false", response=h(24))
    with pytest.raises(ValidationError):
        make([LEAD] * 65)


def test_final_acceptance_alone_gives_no_use_credit():
    trace = make([EDIT], "N")
    key = trace.seal()
    grade = Grade(trace=key, artifact=h(9), passed=True)
    seen = assess(trace, key, h(9), grade=grade)
    assert seen.accepted and not any(
        [seen.shown, seen.detailed, seen.followed, seen.edited, seen.verified]
    )
