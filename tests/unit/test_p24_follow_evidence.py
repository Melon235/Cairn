"""Review new questions independently from the first attempt."""

import pytest

from cloud.codex.p21 import libraries
from cloud.codex.p21.core import Stop, digest, file, load, sha
from cloud.codex.p24 import evidence
from cloud.codex.p24.follow import corpus, design, lock, review, run


def test_released_archives_are_pinned_to_distinct_packages():
    assert corpus.PACKAGES == design.cohort(corpus.REJECTED)
    source = run.HERE / "releases.json"
    assert sha(file(source)) == corpus.RELEASES
    items = load(source)
    assert {k: r["version"] for k, r in items.items()} == dict(corpus.PACKAGES)
    hashes = []
    for name, row in items.items():
        assert row["license"] == "MIT" and row["modules"] >= 5
        assert row["root"] == name + "-" + row["version"]
        for field in ("bdist_wheel", "sdist"):
            note = row[field]
            assert note["url"].startswith("https://files.pythonhosted.org/packages/")
            assert note["url"].endswith("/" + note["file"])
            assert note["file"].startswith(row["root"])
            assert 0 < note["bytes"] <= 6 * 1024 * 1024
            hashes.append(note["sha256"])
            if note["file"] in libraries.TEST_TOOLS:
                assert libraries.TEST_TOOLS[note["file"]] == note["sha256"]
    evidence.hashes(hashes)


@pytest.mark.parametrize("field", ["seal", "lab", "grader", "image", "reader"])
def test_mixing_installations_or_replays_fails(field):
    base = dict(
        lab=lock.LAB,
        reader=lock.READER,
        grader=lock.GRADER,
        image=lock.IMAGE,
        inputs=digest("fixture"),
        seal=digest("seal"),
    )
    review.configuration(base)
    with pytest.raises(Stop):
        review.configuration(base | {field: base["inputs"]})


@pytest.mark.parametrize(
    "edit", ["route", "order", "size", "negative", "decoy", "count", "coercion", "empty"]
)
def test_auxiliary_reader_is_checked_in_its_own_context(edit):
    def view():
        return dict(rank=1, size=120, files=2, decoy=0)

    entry = dict(
        initial=view(),
        previous=view(),
        guided=view(),
        candidate=view(),
        route="SYMBOL",
        prior_route="SYMBOL",
        opened=1,
        messages=3,
    )
    review.visible(entry)
    if edit == "route":
        entry["prior_route"] = "DIRECT"
    elif edit == "order":
        entry["initial"]["rank"] = 2
    else:
        entry["prior_route"] = "REPORT"
        changes = {
            "size": {"size": 3673},
            "negative": {"rank": -1},
            "decoy": {"decoy": 1},
            "count": {"files": 4},
            "coercion": {"rank": True},
            "empty": {"files": 0, "rank": 0},
        }
        entry["initial"].update(changes[edit])
    with pytest.raises(Stop):
        review.visible(entry)


def test_repeated_history_has_the_same_decisions_with_a_separate_receipt():
    from cloud.codex.p24 import review as audit

    original = evidence.record("development", "dev", evidence.DEVELOPMENT)
    latest = review.record("links", audit.LINKS)
    summary = review.handoff(latest)
    assert summary["outcomes"] == 112 and summary["messages"] == 240
    assert summary["rejected"] == 96 and summary["harmful"] == 0
    assert summary["directed"] == 56 and summary["screen"]
    assert latest["transitions"] == original["transitions"]
    assert latest["reader"] != original["reader"]
    assert latest["seal"] != original["history"]
    with pytest.raises(Stop, match="UNPINNED"):
        review.record("links", evidence.DEVELOPMENT)
    latest["transitions"]["rows"][-1]["opened"] = 1
    with pytest.raises(Stop):
        review.handoff(latest)


def test_new_confirmation_recomputes_main_effects_and_all_stress_controls():
    from cloud.codex.p24 import review as audit

    actual = review.review(audit.LINKS, audit.REVISED, audit.STRESS)
    assert not actual["edited_outcomes_measured"] and not actual["independently_authored"]
    assert actual["conditions"] == 96 and actual["extra"] == 160
    assert actual["messages"] == actual["conditions"] + 2 * actual["opened"]
    gates = actual["checks"]
    assert gates["retained"] == (gates["ranking"] and gates["handover"] and gates["stress"])
    assert gates["stress"] == (not any(actual["stress"].values()))
    assert (
        sum(p["mislabeled"]["from_correct"] for p in actual["examples"].values())
        == actual["stress"]["distracted"]
    )
    assert actual["reader"] != audit.lock.READER
    for scope, counts in actual["totals"].items():
        assert counts["readers"]["candidate"]["n"] == 48
        assert actual["issues"][scope]["issues"] == 16
        assert sum(actual["changes"][scope]["groups"].values()) == 16
        for item in actual["examples"][scope].values():
            assert item["new_decoys"] == item["from_correct"] + item["from_other"]
    with pytest.raises(Stop, match="UNPINNED"):
        review.review(audit.LINKS, audit.MAIN, audit.STRESS)


@pytest.mark.parametrize("edit", ["missing", "swapped", "score", "retained", "prior", "other"])
def test_revision_cannot_suppress_or_substitute_a_control(edit):
    from cloud.codex.p24 import review as audit

    source = review.record("results", audit.REVISED)
    if edit == "missing":
        source["rows"].pop()
    elif edit == "swapped":
        source["rows"].reverse()
    elif edit == "score":
        source["scopes"]["whole"]["total"]["readers"]["candidate"]["first"] += 1
    elif edit == "retained":
        source["screen"] = not source["screen"]
    elif edit == "prior":
        source["changes"]["limited"]["initial"]["first"] += 1
    else:
        source["corpus"] = evidence.sealed.CORPUS
    with pytest.raises(Stop):
        review.scoring(source, review.pins())
