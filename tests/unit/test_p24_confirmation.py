"""Cohort and scope validation before any fresh observations."""

from copy import deepcopy
from pathlib import Path

import pytest

from cloud.codex.p21.core import Stop, digest, file, load, save, sha
from cloud.codex.p23 import common
from cloud.codex.p24 import corpus as original
from cloud.codex.p24 import plan
from cloud.codex.p24.follow import corpus, design, sealed


def test_confirmation_is_disjoint_and_scopes_match():
    fresh = corpus.pinned()
    assert len(fresh) == 32
    assert corpus.PACKAGES == design.CANDIDATES
    assert sealed.READER_COMMIT == "f26df14e2c182181dea6b749b37ce2198d08184f"
    old = original.pinned()
    assert {v["subjects"] for v in old.values()}.isdisjoint(
        v["subjects"] for v in fresh.values()
    )
    assert {v["labels"] for v in old.values()}.isdisjoint(v["labels"] for v in fresh.values())
    assert {h[0] for v in old.values() for h in v["texts"]}.isdisjoint(
        h[0] for v in fresh.values() for h in v["texts"]
    )
    for p in range(1, 5):
        group = []
        for i in range(1, 5):
            a, b = [fresh[f"{p}-{i}-{s}"] for s in plan.SCOPES]
            assert a["subjects"] != b["subjects"]
            assert dict(a, subjects=b["subjects"]) == b
            assert set(a["tests"]) == {"positive", "interrupt", "distractor", "sequence"}
            assert len(set(a["tests"].values())) == 4
            group.append(a["language"])
        assert sorted(group) == ["en", "en", "zh", "zh"]


@pytest.mark.parametrize(
    "edit", ["schema", "extra", "rejected", "version", "releases", "stale"]
)
def test_corpus_cannot_be_substituted_before_retrieval(edit, tmp_path, monkeypatch):
    original_pin = load(corpus.HERE / "corpus.json")
    data = deepcopy(original_pin["payload"])
    version = corpus.version()
    if edit == "schema":
        data["roster"] = digest("drift")
    elif edit == "extra":
        data["cases"]["other"] = data["cases"]["1-1-limited"]
    elif edit == "rejected":
        data["rejected"] = [["toml", "SOURCE"]]
    elif edit == "version":
        data["version"] = digest("changed")
    elif edit == "releases":
        data["releases"] = digest("bad")
    note = common.attested("p24-follow-corpus", data)
    save(tmp_path / "corpus.json", note)
    monkeypatch.setattr(corpus, "HERE", tmp_path)
    monkeypatch.setattr(corpus, "version", lambda: version)
    if edit != "stale":
        monkeypatch.setattr(sealed, "CORPUS", digest(note))
        monkeypatch.setattr(sealed, "ELIGIBLE", digest(data))
    with pytest.raises(Stop):
        corpus.pinned()


def test_one_empty_package_marker_is_included_in_the_archive_counts():
    manifest = corpus.HERE / "releases.json"
    assert sha(file(manifest)) == corpus.RELEASES
    releases = load(manifest)
    projects = common.attest("p24-follow-corpus", load(corpus.HERE / "corpus.json"))["projects"]
    assert sum(v["files"] for v in projects.values()) == 32
    for name, expected in corpus.PACKAGES:
        assert projects[name]["files"] == releases[name]["modules"] >= 5
        assert releases[name]["version"] == expected
        assert releases[name]["license"] == "MIT"
        root = Path(releases[name]["root"])
        assert root.name == str(root) == name + "-" + expected
