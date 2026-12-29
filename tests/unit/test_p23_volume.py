import copy
import zlib

import pytest
from cryptography.exceptions import InvalidSignature

from cloud.codex.p21.core import digest, raw
from cloud.codex.p23 import common, fleet, volume


def test_48_closed_entries_rebuild_sixteen_trees(tmp_path):
    note = fleet.synthetic(False)
    reference, blob = fleet.prepare(note)
    actual = volume.verify(volume.expand(blob), reference["anchor"], materialize=tmp_path)
    assert actual["count"] == 48
    assert len(actual["trees"]) == 16
    returned = volume.outbound(note)
    assert "seeds" not in returned
    assert volume.reopen(returned, note["payload"]["seeds"]) == note
    for line, want in actual["trees"].items():
        tree = tmp_path / line
        assert (
            volume.snapshot(
                {
                    str(p.relative_to(tree)): p.read_text()
                    for p in tree.rglob("*")
                    if p.is_file()
                }
            )
            == want
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("start", "1" * 64),
        ("end", "1" * 64),
        ("passed", 1),
        ("commit", "42"),
        ("delta", {}),
        ("brief", {"meta": {}}),
        ("grade", "not-signed"),
        ("closed", "7" * 63),
    ],
)
def test_corrupt_payload_rejected_even_if_signed_by_exercise(field, value):
    note = fleet.synthetic(True)
    data = copy.deepcopy(note["payload"])
    data["records"][0][field] = value
    bad = common.attested(volume.PURPOSE, data)
    with pytest.raises(ValueError):
        volume.verify(bad, digest(bad))


def test_counter_duplicate_and_wrong_arm_rejected():
    data = fleet.synthetic(True)["payload"]
    for field in ("closed", "cell"):
        alias = copy.deepcopy(data)
        alias["records"][1][field] = alias["records"][0][field]
        forged = common.attested(volume.PURPOSE, alias)
        with pytest.raises(ValueError):
            volume.verify(forged, digest(forged))


def test_original_signer_and_exact_source_required():
    note = fleet.synthetic(True)
    parcel = volume.outbound(note)
    seed = copy.deepcopy(note["payload"]["seeds"])
    seed["1"]["app/other.py"] = "#"
    forged = volume.reopen(parcel, seed)
    with pytest.raises(InvalidSignature):
        volume.verify(forged, digest(forged))
    with pytest.raises(ValueError):
        volume.verify(forged, digest(note))


def test_strict_volume_framing():
    value = {"a": 7}
    blob = zlib.compress(raw(value))
    assert volume.expand(blob) == value
    for bad in (
        blob + blob,
        blob[:-1],
        zlib.compress(b'{"a":7,"a":7}'),
        zlib.compress(b"x" * (volume.MAX + 1)),
    ):
        with pytest.raises(ValueError):
            volume.expand(bad)
