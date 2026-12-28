"""Verify a detached custodian signature, not just a valid-shaped handover."""

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cairn.context import TaskScope
from cairn_continuity.handover import Receipt, concepts
from cloud.codex.p15 import claim
from cloud.codex.p21.core import Stop, digest, sha
from cloud.codex.p22 import handover_cases as fixed
from cloud.codex.p22 import sessions


def signed():
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes_raw().hex()
    rows = {}
    for name in fixed.PROOFS:
        proof = Receipt(
            batch=fixed.BATCH,
            line=fixed.LINE,
            step=1,
            arm="G",
            project="subject",
            workspace="p17",
            scope_sha256=digest(TaskScope().model_dump()),
            commit="a" * 40,
            result="FAILED" if name == "failed" else "ACCEPTED",
            delivery_sha256=fixed.delivery(),
            topics=concepts(fixed.TASK),
            primary=fixed.PRIMARY if name == "selected" else None,
            changes=tuple(
                dict(path=p, content=sha(fixed.source(2)[p]))
                for p in sorted([fixed.PRIMARY, fixed.OTHER])
            ),
        )
        item = proof.model_dump(mode="json")
        rows[name] = dict(
            item=item, envelope=claim.signed(sessions.validate(item, "G", name), key)
        )
    return rows, public


def test_verifier_rejects_unsigned_relabelled_or_missing_choices():
    rows, key = signed()
    sessions.verify(rows, key, "G")
    with pytest.raises(Stop):
        sessions.verify(rows, key, "B")
    with pytest.raises(Stop):
        sessions.verify({"failed": rows["failed"]}, key, "G")
    rows["selected"]["item"]["primary"] = fixed.OTHER
    with pytest.raises(Stop):
        sessions.verify(rows, key, "G")


def test_cannot_exchange_signed_decisions():
    rows, key = signed()
    rows["selected"]["envelope"] = rows["several"]["envelope"]
    with pytest.raises(InvalidSignature):
        sessions.verify(rows, key, "G")


def test_stale_or_unopened_display_is_never_a_correct_read():
    label = fixed.CASES[0]
    p = sha(fixed.PRIMARY.encode())
    row = dict(
        input=digest(label[2]),
        arm="G",
        route=label[-1],
        shown=1,
        detail=1,
        messages=3,
        guided={},
        candidate=dict(view="a" * 64, size=700, candidates=[[p, 500]]),
        opened=[[p, sha(fixed.source(2)[fixed.PRIMARY])]],
    )
    assert sessions.score(row, "G", label)["correct"] == 1
    for mistake in [[], [[p, sha(fixed.source(1)[fixed.PRIMARY])]], [row["opened"][0]] * 2]:
        with pytest.raises(Stop):
            sessions.score(dict(row, opened=mistake), "G", label)
