import copy

import pytest
from cryptography.exceptions import InvalidSignature

from cloud.codex.p21 import packet
from cloud.codex.p21.core import Stop, digest, raw, sha
from cloud.codex.p23 import (
    blind,
    book,
    common,
    demo,
    orders,
    ordinary,
    plan,
    release,
    render,
    series,
    tryout,
)


def test_wide_ticket_roundtrips_with_same_visible_text():
    base = demo.example()[1]
    projected = tryout.stand_in(1)[1]
    text = projected["meta"][orders.NOTES]
    before = text.replace("\n", "") + "\n"
    assert len(before) == 2047 and max(map(len, text.splitlines())) <= render.LIMIT
    assert series.step(projected) == series.step(base)
    initial = copy.deepcopy(projected)
    initial["meta"][orders.NOTES] = before
    assert render.project(initial) == projected
    assert initial != projected


def test_indivisible_multibyte_string_cannot_silently_lose_tail():
    from cloud.codex.p21.core import decode

    b = demo.example()[1]
    obj = decode(b["meta"][orders.NOTES].encode())
    obj["field"] = "🍉" * 1000
    b["meta"][orders.NOTES] = raw(obj).decode() + "\n"
    with pytest.raises(Stop, match="LINE_CAP"):
        render.project(b)
    with pytest.raises(Stop, match="NONCANONICAL"):
        b["meta"][orders.NOTES] = " " + b["meta"][orders.NOTES]
        render.project(b)


def test_source_check_binds_entry_and_immutable_specimen():
    seed, b, r, p = tryout.stand_in(1)
    tree = seed | b["meta"] | {packet.SPECIMEN: r["test"]}
    data = ordinary.sources(tree, b, p["command"])
    assert b"from depot.desk import main" in data["conftest.py"]
    with pytest.raises(Stop):
        ordinary.sources(tree, b, p["preview"])
    tree[packet.CHECK] = "def test_forged(): pass\n"
    with pytest.raises(Stop):
        ordinary.sources(tree, b, p["command"])


def items():
    seed, b, r, _ = tryout.stand_in(1)
    path = series.step(b)
    values = []
    for n in range(1, 9):
        delta = {path: r["first"], packet.SPECIMEN: r["test"]}
        end = digest(common.hashes(seed | b["meta"] | delta))
        cell = dict(project=1, step=1, number=n, arm="NGVB"[(n - 1) % 4])
        job = dict(cell=cell, seed=seed, brief=b, history=[])
        data = dict(
            claim=dict(cell=cell), drafts=[dict(delta=delta, check=None)], result=dict(end=end)
        )
        values.append(
            dict(job=job, row=data, local=dict(tests=[dict(tree=end)]), stamp=digest(n))
        )
    return values


def verdict(body, *, individual):
    example = items()[0]
    return dict(
        submitted=digest(body),
        history=digest(common.hashes(example["job"]["seed"])),
        tree=example["row"]["result"]["end"],
        previous=digest(0),
        result="previous",
        wheel=digest(1),
        installation=digest(2),
        specimen=sha(body["delta"][packet.SPECIMEN].encode()),
        checks=digest(3),
        passed=False,
        count=15,
    )


def test_rejudge_different_ids_and_same_verdict_with_each_specimen_locked():
    group = items()
    key, packet = release.mask(group)
    alias = blind.items(packet)
    other, again = release.mask(group)
    assert set(alias).isdisjoint(blind.items(again))
    assert len(alias) == 8 and all(set(v) == set(blind.ARTIFACT) for v in alias.values())
    one = blind.grade(packet, verdict, individual=False)
    two = blind.grade(again, verdict, individual=True)
    first = release.unlock(group, key, packet, one)
    second = release.unlock(group, other, again, two, second=True)
    assert first == second
    assert len(first) == 8 and not any(v[0]["passed"] for v in first)
    with pytest.raises(Stop):
        release.unlock(group, key, packet, two, second=True)
    with pytest.raises(Stop):
        release.unlock(group, other, packet, one)
    with pytest.raises(Stop):
        release.unlock(group, key, packet, one, second=True)
    with pytest.raises(Stop):
        release.unlock(group[::-1], key, packet, one)


@pytest.mark.parametrize(
    "attack", ["missing", "tree", "old", "switch", "reveal", "stamp", "rewrite"]
)
def test_unknown_or_unbound_inputs_are_never_scores(attack):
    group = items()
    key, payload = release.mask(group)
    answers = blind.grade(payload, verdict, individual=False)
    data = answers["payload"]
    alias = next(iter(data["results"]))
    entry = data["results"][alias]
    if attack == "missing":
        del data["results"][alias]
    if attack == "tree":
        entry["tree"] = "a" * 64
    if attack == "old":
        entry["history"] = "a" * 64
    if attack == "switch":
        entry["submitted"] = digest(["wrong"])
    if attack == "reveal":
        payload["payload"][alias]["arm"] = "N"
        with pytest.raises(Stop, match="MASK"):
            blind.items(common.attested("inbox", payload["payload"]))
    if attack == "stamp":
        group[0]["stamp"] = digest(55)
    if attack == "rewrite":
        entry["passed"] = True
    with pytest.raises((Stop, InvalidSignature)):
        release.unlock(group, key, payload, common.attested("verdicts", data))


def test_history_never_substitutes_a_different_line_or_the_oracle():
    cells = plan.schedule("study")
    prefix = [dict(cell=c, passed=False, delta={"index": i}) for i, c in enumerate(cells[:48])]
    cell = cells[48]
    own = release.history(cell, prefix)
    assert len(own) == 3
    assert all(not r["passed"] and r["cell"]["arm"] == cell["arm"] for r in own)
    with pytest.raises(Stop, match="PREFIX"):
        release.history(cell, prefix[:32])
    with pytest.raises(Stop, match="PREFIX_ORDER"):
        release.history(cell, prefix[::-1])


def test_incomplete_allocations_cannot_reopen(tmp_path, monkeypatch):
    monkeypatch.setattr(book, "ROOT", tmp_path)
    monkeypatch.setattr(book.counter, "WITNESS", tmp_path / "meter")
    for k in ("runs", "ordinary", "meter"):
        (tmp_path / k).mkdir(mode=0o700)
    assert book.filled(0, 8) == 0
    claim = tmp_path / "runs/01"
    claim.mkdir(mode=0o700)
    (claim / "claim").write_bytes(b"{}")
    with pytest.raises(Stop, match="GAP"):
        book.filled(0, 8)
    (tmp_path / "meter/01").mkdir(mode=0o700)
    with pytest.raises(Stop, match="UNCONFIRMED"):
        book.filled(0, 8)
    (claim / "closed").write_bytes(b"{}")
    # Directory classification alone grants no authority to trust an invalid seal.
    assert book.filled(0, 8) == 1
    with pytest.raises(Stop, match="SPENT"):
        book.filled(0, 0)
