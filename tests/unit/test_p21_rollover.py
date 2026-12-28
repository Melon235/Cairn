"""Cold hand-off claims bind the full ordered public digest list and separate boots."""

import copy

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloud.codex.p15 import claim
from cloud.codex.p20.recovery.state import public
from cloud.codex.p21 import core, rollover


def sample():
    items = rollover.material(probe=True)
    key = Ed25519PrivateKey.generate()
    proof = rollover.statement(items, ["1" * 64, "2" * 64], "3" * 64, "4" * 64, "5" * 64)
    return items, dict(public=public(key), receipt=claim.signed(proof, key))


def test_public_smoke_is_unscored():
    items, frame = sample()
    assert rollover.verify(frame, items) == core.digest(frame)
    result = frame["receipt"]["payload"]
    assert result["counts"]["projected"] == 6 and result["counts"]["restored"] == 3
    assert not result["authorized"] and not result["requests"]


@pytest.mark.parametrize(
    "case",
    [
        "pair",
        "program",
        "order",
        "volume",
        "trace",
        "subject",
        "catalog",
        "transfer",
        "control",
        "capable",
        "power",
        "physical",
        "head",
        "wrong",
    ],
)
def test_no_retargeting_or_promotion(case):
    inputs, record = sample()
    payload = record["receipt"]["payload"]
    if case == "pair":
        payload["boots"] *= 2
    elif case == "program":
        inputs["additional"] = core.ZERO
    elif case == "order":
        inputs["entries"].reverse()
    elif case == "volume":
        payload["disk"] = "8" * 64
    elif case == "trace":
        payload["trace"] = core.ZERO
    elif case == "subject":
        record["public"] = public(Ed25519PrivateKey.generate())
    elif case == "catalog":
        payload["catalog"] = core.ZERO
    elif case == "transfer":
        payload["counts"]["invalid_transfers"] = 0
    elif case == "control":
        payload["counts"]["excluded"] = 0
    elif case == "capable":
        payload["authorized"] = True
    elif case == "power":
        payload["power_loss_after_export"] = False
    elif case == "physical":
        payload["physically_separate"] = True
    elif case == "head":
        payload["boots"].reverse()
    else:
        payload["boots"][1] = payload["boots"][0]
    with pytest.raises((InvalidSignature, ValueError)):
        rollover.verify(record, inputs)


def test_signature_cannot_overrule_scope():
    entries, record = sample()
    message = copy.deepcopy(record["receipt"]["payload"])
    message["physically_separate"] = True
    key = Ed25519PrivateKey.generate()
    modified = dict(public=public(key), receipt=claim.signed(message, key))
    with pytest.raises((InvalidSignature, ValueError)):
        rollover.verify(modified, entries)


def test_published_recovery_uses_all_deliveries():
    from cloud.codex.p21 import judge

    record = core.load(core.HERE / "rollover.json")
    inputs = rollover.material()
    assert len(inputs["entries"]) == len(set(inputs["entries"])) == 72
    assert inputs["data"] == core.digest(judge.verify())
    assert rollover.verify(record, inputs) == core.digest(record)
    claim = record["receipt"]["payload"]
    assert claim["counts"] == dict(
        projected=72, restored=36, excluded=1, replayed=72, id_conflicts=2, invalid_transfers=5
    )
    assert claim["power_loss_after_export"] and not claim["physically_separate"]
    assert not claim["authorized"] and not claim["requests"]
    with pytest.raises((InvalidSignature, ValueError)):
        rollover.verify(record, rollover.material(probe=True))
