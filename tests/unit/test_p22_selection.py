"""Test selection without any external problems, answers or services."""

from pathlib import Path

import pytest

from cloud.codex.p21.core import Stop, load, sha
from cloud.codex.p22 import materials, selection


def stock():
    return [
        dict(
            project=key if "/" in key and key not in selection.old.MODULES else selection.DJ,
            group=key,
            identity=f"s-{n}-{k}",
            base=f"{n * 100 + k:040x}",
            text=f"Ticket {n} {k} with code\nexample_var = 1",
        )
        for n, (key, size) in enumerate(selection.QUOTAS.items())
        for k in range(size)
    ]


def test_cut_is_disjoint_and_order_independent():
    rows = stock()
    assert len(rows) == 30
    assert selection.plan(rows) == selection.plan(rows[::-1])
    rows[0]["text"] += " modified"
    assert selection.plan(rows) != selection.plan(stock())


@pytest.mark.parametrize("field", ["identity", "base", "text"])
def test_no_duplicates(field):
    entries = stock()
    entries[0][field] = entries[1][field]
    with pytest.raises(Stop):
        selection.select(entries)


def test_no_fill_from_another_project():
    rows = stock()
    with pytest.raises(Stop):
        selection.select([*rows[1:], rows[-1] | {"base": "a" * 40}])


def test_source_commitments():
    lock = materials.PIN
    assert sha(lock.read_bytes()) == materials.PIN_SHA
    entries = load(lock)
    assert len(entries) == len(set(entries.values())) == 30
    for commit, fingerprint in entries.items():
        assert len(bytes.fromhex(commit)) == 20 and len(bytes.fromhex(fingerprint)) == 32


@pytest.mark.parametrize("owner", ["user/repo", "django/django/..", "http://invalid"])
def test_unknown_origin(owner):
    with pytest.raises(Stop):
        materials.get(owner, "f" * 40)


def test_exclusive_packet_validation(tmp_path: Path):
    root = tmp_path / "record"
    root.mkdir(mode=0o700)
    code = root / "code"
    code.mkdir(mode=0o700)
    materials.save(root / "request.json", {"ordinal": 4})
    path = code / "item.py"
    path.write_bytes(b"value = 1")
    files = {path.name: path.read_bytes()}
    materials.check(root, {"ordinal": 4}, files)
    path.write_bytes(b"value = 2")
    with pytest.raises(Stop):
        materials.check(root, {"ordinal": 4}, files)
