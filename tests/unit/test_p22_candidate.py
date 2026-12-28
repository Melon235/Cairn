"""The optional pre-registration wrapper binds only pinned, read-only candidates."""

from pathlib import Path

import pytest

from cloud.codex.p21.core import Stop, decode, digest, file, sha
from cloud.codex.p22 import candidate


def test_manifest_pins_the_product_tests_docs_and_scripts():
    manifest = file(candidate.HERE / "candidate.json")
    assert sha(manifest) == candidate.REGISTERED
    hashes = decode(manifest)
    assert len(hashes) == len(candidate.FILES) == 12
    assert set(hashes) == set(candidate.FILES)
    assert all(len(v) == 64 for v in hashes.values())


@pytest.mark.parametrize(
    "mode",
    [
        "",
        "grade",
        "collect",
        "observe",
        "unseen",
        "audit",
        "--help",
        "launch",
        "unseen-smoke test",
    ],
)
def test_staging_never_accepts_new_commands(mode):
    with pytest.raises(Stop):
        candidate.run(mode)


def test_overlay_has_nine_read_only_bindings_and_preserves_isolation():
    entry = file(candidate.HERE / "lab.sh").decode()
    adjusted = candidate.overlay(entry, Path("/tmp/control"))
    assert adjusted.count("--ro-bind") == entry.count("--ro-bind") + 9
    assert adjusted.count("--bind") == entry.count("--bind")
    for key in [
        "--unshare-net",
        "--unshare-user",
        "--die-with-parent",
        "--cap-drop ALL",
        "--clearenv",
    ]:
        assert adjusted.count(key) == entry.count(key) > 0
    for key in candidate.FILES:
        prefix = f"/tmp/control/{key}"
        assert (prefix in adjusted) == (
            key.startswith("cairn_continuity/") or key in candidate.TOOLS
        )
    for template in (entry * 2, "echo changed"):
        with pytest.raises(Stop):
            candidate.overlay(template, Path("/tmp/control"))


@pytest.mark.parametrize("change", ["byte", "manifest", "extra", "path"])
def test_forged_source_is_not_executed(tmp_path, monkeypatch, change):
    from cloud.codex.p21.core import raw

    folder = tmp_path / "edition"
    folder.mkdir(mode=0o700)
    hashes = {}
    for k in candidate.FILES:
        target = folder / k
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(k.encode())
        hashes[k] = sha(k.encode())
    metadata = tmp_path / "candidate.json"
    metadata.write_bytes(raw(hashes))
    monkeypatch.setattr(candidate, "STAGE", folder)
    monkeypatch.setattr(candidate, "HERE", tmp_path)
    monkeypatch.setattr(candidate, "REGISTERED", digest(hashes))
    assert len(candidate.checked(installed=False)) == 12
    if change == "manifest":
        metadata.write_bytes(raw(hashes) + b" ")
    elif change == "extra":
        hashes["other"] = sha(b"")
        metadata.write_bytes(raw(hashes))
        monkeypatch.setattr(candidate, "REGISTERED", digest(hashes))
    elif change == "path":
        file_path = folder / "lab.sh"
        file_path.rename(tmp_path / "old")
        file_path.symlink_to(tmp_path / "old")
    else:
        (folder / "lab.sh").write_bytes(b"changed")
    with pytest.raises(Stop):
        candidate.checked(installed=False)
