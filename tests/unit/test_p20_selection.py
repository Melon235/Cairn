"""Inputs to the additional evaluation are distinct from the Django development cases."""

from pathlib import Path

import pytest

from cloud.codex.p20 import confirm
from cloud.codex.p20.blind import packet
from cloud.codex.p20.blind.acquire import checksum
from cloud.codex.p20.follow import materials


def row():
    return [
        "pydata/xarray",
        "xarray__example",
        "diff --git a/xarray/demo.py b/xarray/demo.py\n",
        "diff --git a/tests/test_demo.py b/tests/test_demo.py\n",
        '["test_name"]',
        "1.0",
        "1" * 40,
        "Report on a sample\nAn example uses empty_slot.",
    ]


@pytest.mark.parametrize(
    ("i", "value"),
    [
        (0, "django/django"),
        (2, "diff --git a/tests/x.py b/tests/x.py\n"),
        (2, "diff --git a/xarray/demo.py b/xarray/demo.py\ndeleted file mode 100644\n"),
        (3, ""),
        (4, "[]"),
        (7, "Find empty_slot"),
        (7, "Find empty_slot\nin demo.py"),
        (7, "General\nno symbols"),
        (7, "General\nvulnerability in empty_slot"),
    ],
)
def test_confirmation_eligibility(i, value):
    entry = row()
    (chosen,) = confirm.eligible([entry])
    assert chosen["base"] == "1" * 40
    entry[i] = value
    assert not list(confirm.eligible([entry]))
    with pytest.raises(ValueError, match="selection"):
        confirm.select([entry])


@pytest.mark.parametrize(
    "path",
    [
        "project/x.py",
        "xarray/test/notes.py",
        "xarray/tests/demo.py",
        "xarray/test_part.py",
        "xarray/testing/plan.py",
        "xarray/doc.toml",
    ],
)
def test_whole_package_rule(path):
    assert not materials.valid(path, "pydata/xarray")
    assert materials.valid("xarray/core/demo.py", "pydata/xarray")


def test_lock_inventory():
    assert checksum(materials.LOCK) == materials.PIN
    assert len(confirm.ROOTS) == 6
    assert all(len(Path(key).parts) == 2 for key in confirm.ROOTS)


def test_packet_private(tmp_path):
    root = tmp_path / "case"
    tree = {"xarray/core/plan.py": b"pass\n"}
    record = dict(
        ordinal=10, project="pydata/xarray", task=row()[-1], tree=packet.inventory(tree)
    )
    directory = root / "code" / "xarray" / "core"
    directory.mkdir(parents=True)
    (directory / "plan.py").write_bytes(b"pass\n")
    packet.save(root / "request.json", packet.encode(record))
    assert materials.check(root) == (record, tree)
    (root / "solution").write_bytes(b"")
    with pytest.raises(ValueError, match="Invalid packet"):
        materials.check(root)
