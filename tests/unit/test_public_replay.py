import json
from collections import Counter

import pytest

from evaluation.development.flash import replay


def test_all_public_refresh_decisions_without_a_git_object_store(monkeypatch):
    def forbidden(*args):
        pytest.fail("portable replay must not need git")

    monkeypatch.setattr(replay, "git", forbidden)
    decisions = replay.run()
    assert len(decisions) == 420
    assert Counter(d["refresh"] for d in decisions) == dict(REUSE=375, REBIND=40, RECHECK=5)
    assert all(d["actual_changed"] == (d["refresh"] == "RECHECK") for d in decisions)


def test_archive_pins_order_source_facets_and_locations():
    rows = json.loads((replay.HERE / "inventory.json").read_bytes())
    raw = replay.ARCHIVE.read_bytes()
    for broken in [rows[::-1], rows[1:], rows + [rows[-1]]]:
        with pytest.raises(ValueError, match="inventory"):
            replay.archived(broken, raw)
    with pytest.raises(ValueError, match="projection archive"):
        replay.archived(rows, raw + b" ")
    data = json.loads(raw)
    assert set(data) == {"values", "trees", "inventory", "schema", "counts"}
    assert all(
        i["path"].startswith("src/cairn/")
        for f in data["values"].values()
        for i in f["anchors"]
    )
    assert not any(x in raw for x in (b"/home/", b"worklogs", b"def ", b"postgresql://"))


def test_both_p1_first_step_series_have_complete_independent_denominators():
    from statistics import median

    from evaluation.development.flash import audit

    data = json.loads((replay.HERE / "latency/p1-first-step.json").read_bytes())
    assert set(data) == {"before_public_example_fix", "before_metadata_timeout"}
    for series in data.values():
        observed = audit.timing(series)
        steps = series["first_step"][10:]
        assert all(s[arm] > 0 for s in steps for arm in ("assist", "off"))
        assert series["summary"] == dict(
            **observed,
            slower=sum(s["added_ms"] > 0 for s in steps),
            off_median_ms=median(s["off"] for s in steps),
            assist_median_ms=median(s["assist"] for s in steps),
        )
