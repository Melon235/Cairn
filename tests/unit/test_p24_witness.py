"""Independent no-spend witness and one-time identity regressions."""

import copy

import pytest
from cryptography.exceptions import InvalidSignature

from cloud.codex.p20.p21 import costs
from cloud.codex.p21.core import Stop, digest, load, save
from cloud.codex.p23 import common, counter
from cloud.codex.p24 import assign, plan, witness


def messages(arm, *, read=False, edit=False, halt=False):
    out = []
    for phase, steps in (
        (
            "locate",
            ["end"]
            if halt
            else (["cairn_read", "read"] if read else []) + ["read", "read", "end"],
        ),
        ("first", ["read", "read", "write", "write", "end"] if edit else []),
    ):
        for i, t in enumerate(steps, 1):
            out.append(
                dict(
                    phase=phase,
                    index=i,
                    request=digest([phase, i]),
                    reply=digest([t, i]),
                    tool=t,
                    tools=counter.allowed(arm, phase),
                    bytes=2000,
                    out=40,
                    visible=phase == "locate" and read,
                )
            )
    return out


@pytest.mark.parametrize(
    "arm,read,edit,halt",
    [
        ("G", True, True, False),
        ("G", False, True, False),
        ("G", True, False, False),
        ("N", False, False, True),
        ("N", False, True, False),
    ],
)
def test_terminal_messages_and_stops(arm, read, edit, halt):
    rows = messages(arm, read=read, edit=edit, halt=halt)
    result = witness.meter(arm, rows)
    assert result["actual_nusd"] == result["provider_requests"] == 0
    assert result["shadow_nusd"] == costs.total((len(rows) * 2000, 0, len(rows) * 40))
    assert result["changes"] == 2 * edit
    assert result["messages"] == len(rows) <= 10


@pytest.mark.parametrize(
    "kind",
    [
        "repeated",
        "gap",
        "huge",
        "huge_reply",
        "invalid_index",
        "wrong_phase",
        "no_end",
        "missing_edit",
        "bad_tool",
        "more",
        "leak",
        "long",
        "empty",
    ],
)
def test_do_not_close_invalid_use(kind):
    rows = messages("G", read=True, edit=True)
    if kind == "repeated":
        rows[-1]["request"] = rows[0]["request"]
    elif kind == "gap":
        rows.pop(3)
    elif kind == "huge":
        rows[1]["bytes"] = 131073
    elif kind == "huge_reply":
        rows[1]["out"] = 2049
    elif kind == "invalid_index":
        rows[0]["index"] = True
    elif kind == "wrong_phase":
        rows[-1]["phase"] = "locate"
    elif kind == "no_end":
        rows.pop()
    elif kind == "missing_edit":
        rows[-2]["tool"] = "read"
    elif kind == "bad_tool":
        rows[1]["tool"] = "shell"
    elif kind == "more":
        rows += copy.deepcopy(rows)
    elif kind == "leak":
        rows[-1]["visible"] = True
    elif kind == "long":
        rows *= 3
    elif kind == "empty":
        rows = []
    with pytest.raises(Stop):
        witness.meter("G", rows)


def test_next_request_occupies_one_more_reserve():
    space = plan.BUDGET - costs.PEAK_OBSERVED - plan.RESERVE
    assert witness.guard(space) == plan.RESERVE
    for spent in [None, True, space + 1, plan.BUDGET, -1, 1.25]:
        with pytest.raises(Stop):
            witness.guard(spent)


def test_no_reusing_a_chain_with_a_changed_claim_or_missing_event(tmp_path):
    claim = {"position": 4}
    events = messages("N", edit=False)
    finish = {"events": digest(events)}
    k, pk = common.keypair()
    previous = digest(claim)
    for i, entry in enumerate([claim, *events, finish]):
        value = dict(index=i, previous=previous, value=entry)
        note = dict(
            public=pk, payload=value, signature=common.signature(k, "p24-counter", value)
        )
        save(tmp_path / f"{i:02}", note)
        previous = digest(note)
    assert witness.verify_record(tmp_path, claim, events, finish) == previous
    with pytest.raises(Stop):
        witness.verify_record(tmp_path, {"position": 5}, events, finish)
    with pytest.raises(Stop):
        witness.verify_record(tmp_path, claim, events[:-1], finish)
    path = tmp_path / "01"
    wrong = load(path, private=True)
    wrong["payload"]["value"]["out"] += 1
    from cloud.codex.p21.core import raw

    path.write_bytes(raw(wrong))
    with pytest.raises(InvalidSignature):
        witness.verify_record(tmp_path, claim, events, finish)


def test_no_duplicate_trial_numbers():
    s = assign.schedule("edits")
    assert len(set(s)) == len(s) == 96
    for i, e in enumerate(s, 1):
        assert assign.cell("edits", i, e)["number"] == i
        with pytest.raises(Stop):
            assign.cell("edits", i, s[i % len(s)])
    with pytest.raises(Stop):
        assign.cell("edits", True, s[0])
