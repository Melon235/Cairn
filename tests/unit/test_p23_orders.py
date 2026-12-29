import copy

import pytest
from cryptography.exceptions import InvalidSignature

from cloud.codex.p21.core import Stop, digest, load
from cloud.codex.p23 import common, custody


def test_public_statement_matches_every_qualification_role():
    data = custody.pinned()
    assert len(data) == 18
    assert len({digest(v["text"]) for v in data.values()}) == 18
    assert all(sorted(r["hashes"]) == sorted(custody.ROLES) for r in data.values())
    q = load(common.HERE / "orders.json")["payload"]["qualification"]
    assert (q["orders"], q["versions"], q["singles"], q["grouped"]) == (18, 72, 360, 1292)
    assert q["source"] == "13a608161e02b5c9a3025c5f845f7e0c501e09655b81ca56734f1547f40085c8"


def test_replaced_task_or_relabelled_role_cannot_be_verified():
    data = load(common.HERE / "orders.json")
    altered = copy.deepcopy(data)
    hashes = altered["payload"]["records"]["2-1"]["hashes"]
    hashes["public"] = hashes["judge"]
    with pytest.raises(InvalidSignature):
        custody.verify(altered)


def test_absolute_archive_equality(tmp_path, monkeypatch):
    data = load(common.HERE / "orders.json")
    monkeypatch.setattr(common, "VAULT", tmp_path)
    monkeypatch.setattr(custody, "pinned", lambda: {})
    monkeypatch.setattr(custody, "verify", lambda note, replay: {})
    for name in custody.ROLES:
        (tmp_path / name).mkdir(mode=0o700)
    from cloud.codex.p21.core import save

    save(tmp_path / "orders.json", data)
    custody.audit()
    with (tmp_path / "orders.json").open("ab") as f:
        f.write(b"\n")
    with pytest.raises(Stop, match="ANCHOR"):
        custody.audit()
