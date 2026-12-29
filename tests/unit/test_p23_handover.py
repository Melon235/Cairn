import copy

import pytest

from cloud.codex.p21.core import Stop, digest, load, save
from cloud.codex.p23 import anchor, book, common, fleet, volume


@pytest.fixture
def ready(monkeypatch, tmp_path):
    cold = tmp_path / "cold"
    cut = tmp_path / "prefix"
    for p in (cold, cut):
        p.mkdir(mode=0o700)
    monkeypatch.setattr(book, "COLD", cold)
    monkeypatch.setattr(book, "CUT", cut)
    payload = fleet.synthetic(False)["payload"]
    payload["status"] = "study"
    handoff = common.attested(volume.PURPOSE, payload)
    manifest, _ = fleet.prepare(handoff)
    parcel = volume.outbound(handoff)
    # Local schema fixture. Uses no real delivery data, signer or VM.
    data = load(common.HERE / "probe.json")["payload"]
    data.update(
        mode="cold",
        manifest=digest(manifest),
        anchor=digest(handoff),
        count=48,
        trees=16,
        restored=digest(manifest["reference"]),
        parcel=digest(parcel),
    )
    receipt = common.attested("recovery", data)
    save(cold / "intent", dict(mode="cold", code=data["code"], manifest=data["manifest"]))
    save(cold / "recovery.json", receipt)
    save(cold / "parcel", parcel)
    save(cut / "handoff", handoff)
    monkeypatch.setattr(anchor, "CUT", digest(handoff), raising=False)
    monkeypatch.setattr(anchor, "COLD", digest(receipt), raising=False)
    return copy.deepcopy(payload)


def test_recovered_bytes_are_distinct_and_equal(ready):
    received, stamp = book.restore(ready)
    assert received == ready["records"] and received is not ready["records"]
    assert stamp == anchor.COLD
    assert received[-1]["cell"]["number"] == 48


@pytest.mark.parametrize(
    "case", ["source", "destination", "other", "extra", "parcel", "application", "preimage"]
)
def test_checkpoint_and_receiver_were_pinned_separately(monkeypatch, ready, case):
    if case == "source":
        monkeypatch.setattr(anchor, "CUT", digest(None))
    if case == "destination":
        monkeypatch.setattr(anchor, "COLD", digest(None))
    if case == "other":
        ready["records"][2]["passed"] = not ready["records"][2]["passed"]
    if case == "extra":
        save(book.COLD / "bypass", {})
    if case == "parcel":
        path = book.COLD / "parcel"
        obj = book.stored(path)
        obj["records"][4]["end"] = digest(0)
        path.write_bytes(common.raw(obj))
    if case == "application":
        ready["seeds"]["2"]["app/tool.py"] = "# Changed"
    if case == "preimage":
        path = book.CUT / "handoff"
        path.write_bytes(common.raw(common.attested(volume.PURPOSE, ready)))
    with pytest.raises(Stop):
        book.restore(ready)
