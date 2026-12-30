"""A completed prefix cannot be relabeled, skipped, substituted or spent twice."""

import pytest
from cryptography.exceptions import InvalidSignature

from cloud.codex.p21.core import ZERO, Stop, digest
from cloud.codex.p23 import common
from cloud.codex.p24 import checkpoints as cp


def chain(change=None):
    previous = ZERO
    result = []
    for i in cp.CUTS:
        data = dict(
            positions=i,
            version=cp.version(),
            previous=previous,
            controller=cp.policy.CONTROLLER,
            tail=digest([i, 1]),
            witness=digest([i, 2]),
            shadow=100 * i,
        )
        if i == 48 and change:
            data.update(change)
        note = common.attested("p24-cut", data)
        result.append(note)
        previous = digest(note)
    return result


def test_every_closed_prefix_required():
    notes = chain()
    assert cp.audit(notes)["positions"] == 96
    for broken in (
        notes[1:],
        notes + [notes[0]],
        list(reversed(notes)),
        [notes[0], *notes[:3]],
    ):
        with pytest.raises(Stop):
            cp.audit(broken)
    notes[0]["payload"]["tail"] = digest("altered")
    with pytest.raises(InvalidSignature):
        cp.audit(notes)


@pytest.mark.parametrize(
    "change",
    [
        {"tail": ZERO},
        {"witness": digest([24, 1])},
        {"controller": digest(3)},
        {"version": "none"},
        {"previous": ZERO},
        {"positions": 47},
        {"shadow": 2400},
        {"shadow": True},
        {"shadow": cp.plan.BUDGET + 1},
        {"comment": "not permitted"},
    ],
)
def test_even_resigned_inconsistent_prefix_is_rejected(change):
    with pytest.raises(Stop):
        cp.audit(chain(change))
