"""Recompute P1.8 aggregates without access to workspaces or private evidence."""

import csv
from collections import Counter

import pytest

from cloud.codex.p18.quality import ROWS, pairs, summary, validated
from cloud.codex.p18.questions import LIMIT, cases


def test_search_matrix_and_development_goals():
    data = validated()
    assert len(data) == 720
    rows = cases()
    assert Counter(r["split"] for r in rows.values()) == {"development": 90, "review": 30}
    for arm in LIMIT:
        old = summary(data, rows, arm, "terms")
        new = summary(data, rows, arm, "guided")
        assert (new["first"], new["top5"], new["locator"], new["other"]) == (
            103,
            116,
            96,
            20060,
        )
        assert (old["first"], old["top5"], old["locator"], old["other"]) == (45, 72, 36, 35003)
        held = [i for i, r in rows.items() if r["split"] == "review"]
        assert pairs(data, held, arm, 5) == {
            (True, True): 16,
            (False, True): 11,
            (True, False): 2,
            (False, False): 1,
        }
        assert summary(data, held, arm, "guided")["other"] == 5347
        assert summary(data, held, arm, "terms")["other"] == 7591
        assert new["first"] * 100 >= 65 * len(rows)
        assert new["top5"] * 100 >= 85 * len(rows)
        assert new["locator"] > old["locator"]
        assert new["other"] * 100 <= 70 * old["other"]
        for k, metric in ((1, "first"), (5, "top5")):
            outcomes = pairs(data, rows, arm, k)
            assert sum(outcomes.values()) == 120
            assert outcomes[False, True] - outcomes[True, False] == new[metric] - old[metric]
        ids = [i for i, r in rows.items() if r["split"] == "development"]
        for method, target in {
            "plain": (21, 34, 19, 20737),
            "terms": (33, 54, 26, 27412),
            "guided": (77, 89, 77, 14713),
        }.items():
            stats = summary(data, ids, arm, method)
            assert tuple(stats[k] for k in ("first", "top5", "locator", "other")) == target


@pytest.mark.parametrize(
    "change", ["duplicate", "missing", "numeric", "budget", "false_locator", "arm"]
)
def test_inconsistent_search_rows_rejected(tmp_path, change):
    rows = ROWS.read_text().splitlines()
    if change == "duplicate":
        rows.append(rows[-1])
    elif change == "missing":
        rows.pop()
    else:
        first = rows[1].split(",")
        if change == "arm":
            first[1] = "N"
        if change == "numeric":
            first[0] = "01"
        if change == "budget":
            first[6] = "9999"
        if change == "false_locator":
            first[3:5] = ["0", "1"]
        rows[1] = ",".join(first)
    target = tmp_path / "invalid.csv"
    target.write_text("\n".join(rows) + "\n")
    with pytest.raises(AssertionError):
        validated(target)


def test_prior_diagnostics_match_public_baseline():
    expected = {}
    with (ROWS.parent.parent / "p17" / "tasks" / "search.csv").open() as stream:
        counters = Counter()
        for row in csv.DictReader(stream):
            if row["input"] != "terms":
                continue
            project = row["project"]
            group = "paired" if row["cohort"] == "development" else "transfer"
            counters[project, group] += 1
            for t in range(1, int(row["target_count"]) + 1):
                expected[project, group, counters[project, group], t] = int(
                    row[f"target_{t}_rank"]
                )
    assert len(expected) == 22
    counts = Counter()
    with ROWS.with_name("compat.csv").open() as stream:
        table = csv.reader(stream)
        assert next(table) == ["project", "cohort", "question", "target", "terms", "guided"]
        for project, group, n, t, old, new in table:
            assert expected.pop((project, group, int(n), int(t))) == int(old)
            assert 0 <= int(new) <= 8
            counts[group] += int(new) > 0
    assert not expected and counts["paired"] == 10 and counts["transfer"] >= 6
