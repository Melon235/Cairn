import hashlib
import struct
import zlib

import pytest

from cairn import history
from cairn.archive_files import read_files, write_files
from cairn.archive_models import ArchivePolicy, Pin
from cairn.errors import CairnError
from cairn.safety import MAX_FILE, canonical
from cairn.store import Store


def test_complete_bundle_pin_and_altered_contents(tmp_path):
    source = Store(tmp_path / "source")
    cutoff = source.publish(
        None,
        {
            "project.json": canonical({"project_id": "example"}),
            "policy.json": canonical({"version": 1}),
        },
    )
    first = history.create_bundle(source, cutoff)
    source.publish(cutoff, {"evidence/new.json": b"{}"})
    assert first == history.create_bundle(source, cutoff)
    entries = history.inspect_bundle(first, cutoff, "example")
    restored = Store(tmp_path / "new")
    history.unpack(restored, first, cutoff, entries)
    assert restored.head() == cutoff and restored.read(cutoff) == source.read(cutoff)
    for bad in (b"", first[:-1], first + b"!", first.replace(b"heads/main", b"heads/else")):
        with pytest.raises(CairnError, match="ARCHIVE_CORRUPT"):
            history.inspect_bundle(bad, cutoff, "example")


def test_preflight_caps_and_disallows_unsupported_object_formats(monkeypatch, tmp_path):
    source = Store(tmp_path / "source")
    cutoff = source.publish(
        None,
        {
            "project.json": canonical({"project_id": "example"}),
            "policy.json": canonical({"version": 1}),
        },
    )
    bundle = history.create_bundle(source, cutoff)
    for limit in ("MAX_OBJECTS", "MAX_INFLATED", "MAX_BUNDLE"):
        with monkeypatch.context() as patch:
            patch.setattr(history, limit, 1)
            with pytest.raises(CairnError, match="ARCHIVE_CORRUPT"):
                history.inspect_bundle(bundle, cutoff, "example")
    header = history._preamble(cutoff)
    # A tiny invalid object declaring just one byte must fail as soon as
    # the decompressor produces the second byte.
    pack = struct.pack(">4sII", b"PACK", 2, 1) + b"\x31" + zlib.compress(b"a" * (MAX_FILE + 1))
    invalid = header + pack + hashlib.sha1(pack, usedforsecurity=False).digest()
    with pytest.raises(CairnError, match="ARCHIVE_CORRUPT"):
        history.inspect_bundle(invalid, cutoff, "example")


@pytest.mark.parametrize(
    "name",
    [
        "../outside",
        "snapshot/../outside",
        "/etc/test",
        "snapshot/.git/HEAD",
        "snapshot/channels/main/records/../../outside",
        "archive/manifest.json",
    ],
)
def test_manifest_paths_do_not_direct_extraction(tmp_path, name):
    with pytest.raises((CairnError, ValueError)):
        write_files(tmp_path / "data", {name: b"junk"})
    assert not (tmp_path / "outside").exists()


def test_closed_archive_file_set_and_old_policy(tmp_path):
    root = tmp_path / "data"
    write_files(root, {"manifest.json": b"{}"})
    (root / "empty-dir").mkdir()
    with pytest.raises(CairnError):
        read_files(root)
    source = Store(tmp_path / "source")
    before = source.publish(
        None,
        {
            "project.json": canonical({"project_id": "example"}),
            "policy.json": canonical({"version": 0}),
        },
    )
    current = source.publish(before, {"policy.json": canonical({"version": 1})})
    with pytest.raises(CairnError, match="ARCHIVE_CORRUPT"):
        history.inspect_bundle(history.create_bundle(source, current), current, "example")


def test_archive_identity_policy_and_utc():
    pin = Pin(
        project_id="shop",
        cutoff_memory_revision="a" * 40,
        created_at="2026-12-14T00:00:00+00:00",
        closure_count=1,
        policy=ArchivePolicy(),
    )
    later = pin.model_copy(update={"created_at": "2026-12-15T00:00:00+00:00"})
    assert pin.identifier == later.identifier
    changed = pin.model_copy(update={"policy": ArchivePolicy(days=6)})
    assert changed.identifier != pin.identifier
    with pytest.raises(ValueError):
        Pin.model_validate({**pin.model_dump(), "created_at": "2026-12-15T00:00:00"})
    for config in (
        {"days": 0},
        {"closures": -1},
        {"auto_delete": True},
        {"timezone": "Not/AZone"},
    ):
        with pytest.raises(ValueError):
            ArchivePolicy(**config)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("policy.json", None),
        ("policy.json", b'{"version":true}'),
        ("policy.json", b'{"version":1.0}'),
        ("project.json", None),
        ("project.json", b'{"project_id":"other"}'),
    ],
)
def test_every_historical_root_needs_current_identity_and_policy(tmp_path, path, value):
    source = Store(tmp_path / "source")
    meta = {
        "project.json": canonical({"project_id": "example"}),
        "policy.json": canonical({"version": 1}),
    }
    one = source.publish(None, meta)
    bad = source.publish(one, {path: value, "evidence/past.json": b"{}"})
    current = source.publish(bad, {path: meta[path], "evidence/past.json": None})
    with pytest.raises(CairnError, match="ARCHIVE_CORRUPT"):
        history.inspect_bundle(history.create_bundle(source, current), current, "example")
