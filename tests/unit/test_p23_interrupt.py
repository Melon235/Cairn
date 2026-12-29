import copy

import pytest
from cryptography.exceptions import InvalidSignature

from cloud.codex.p21.core import Stop, digest, file, load, sha
from cloud.codex.p23 import anchor, common, counter, fleet, interrupt


def test_power_loss_control_uses_different_kernels_and_one_consumable_permission():
    note = load(common.HERE / "probe.json")
    assert digest(note) == anchor.PROBE
    data = fleet.validate(note)
    assert data["mode"] == "probe" and data["count"] == 2
    assert data["physical"] is False and data["provider"] == 0
    assert data["recovery"]["refused"] == list(fleet.CHECKS)
    assert len(set(data["recovery"]["boots"])) == 2
    data["recovery"]["boots"][1] = data["recovery"]["boots"][0]
    with pytest.raises(InvalidSignature):
        fleet.validate(note)
    with pytest.raises(Stop):
        fleet.validate(common.attested("recovery", data))


def test_rejection_chain_prevents_reopening_signed_or_incomplete_results():
    path = common.HERE / "interruptions.json"
    assert sha(file(path)) == anchor.INTERRUPTIONS
    notes = load(path)
    assert interrupt.check(notes) == dict(refused=7, frames=43, provider=0)
    bad = copy.deepcopy(notes)
    del bad["signed"]
    with pytest.raises(Stop):
        interrupt.check(bad)
    data = bad["claimed"]["payload"]
    data.update(counter_closed=True)
    notes["claimed"] = common.attested("counter-interruption", data)
    with pytest.raises(Stop):
        interrupt.check(notes)


@pytest.mark.parametrize("reason", ["duplicate", "quota", "tools", "control", "unknown"])
def test_refuses_even_with_fresh_claim(reason):
    _, events, _ = interrupt.setup("duplicate")
    if reason == "duplicate":
        events[1]["request"] = events[0]["request"]
    if reason == "quota":
        events[0]["out"] = 2049
    if reason == "tools":
        events[0]["tools"] = ["cairn_read", "read"]
    if reason == "control":
        events.pop()
    if reason == "unknown":
        events[0]["visible"] = True
    with pytest.raises(Stop):
        counter.meter("N", events)
