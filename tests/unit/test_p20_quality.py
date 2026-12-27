"""Recount the public observations and reject missing or contradictory measurements."""

import csv
import shutil

import pytest

from cloud.codex.p18.questions import LIMIT
from cloud.codex.p20.quality import HERE, opening, scores, summarize


def test_complete_opening_and_regression_matrices():
    data = scores()
    assert len(data["regression"]) == 480 and len(data["opening"]) == 144
    rows = opening()
    for arm in LIMIT:
        positives = [i for i, r in rows.items() if r["answer"] == "1"]
        negatives = [i for i, r in rows.items() if r["answer"] == "0"]
        found = summarize(data["opening"], positives, arm, "handoff")
        refused = summarize(data["opening"], negatives, arm, "handoff")
        assert found["first"] == found["locator"] == 18 and not found["other"]
        assert refused["empty"] == 18 and not refused["wrong_only"]
        for group in data.values():
            for (case, budget, method), observed in group.items():
                pair = group[case, "G", method]
                assert observed[:3] == pair[:3] and observed[4:] == pair[4:]
                assert observed[3] == pair[3] + (233 if budget == "B" else 0)


@pytest.mark.parametrize(
    "fault", ["missing", "duplicate", "cap", "bytes", "rank", "extra", "no-answer", "language"]
)
def test_contradictions(tmp_path, fault):
    for file in ("regression.csv", "opening.csv"):
        shutil.copyfile(HERE / file, tmp_path / file)
    path = tmp_path / "opening.csv"
    rows = list(csv.reader(path.read_text().splitlines()))
    if fault == "missing":
        rows.pop()
    elif fault == "duplicate":
        rows.append(rows[-1])
    elif fault == "cap":
        rows[1][6] = "9000"
    elif fault == "bytes":
        rows[1][8] = "100000"
    elif fault == "rank":
        rows[1][3] = "9"
    elif fault == "extra":
        rows[1][0] = "01"
    elif fault == "no-answer":
        row = next(row for row in rows if row[0] == "4")
        row[3:] = ["1", "1", "1", "700", "92", "0"]
    else:
        rows[1][1] = "N"
    with path.open("w", newline="") as handle:
        csv.writer(handle).writerows(rows)
    with pytest.raises(ValueError):
        scores(tmp_path)


def test_regression_pairs_keep_support_and_reduce_irrelevant_bytes():
    from cloud.codex.p18.questions import cases

    data = scores()["regression"]
    rows = cases()
    for arm in LIMIT:
        for lang, expected in (
            ("zh", (54, 60, 55, 7395)),
            ("en", (29, 30, 23, 3286)),
            ("mixed", (25, 29, 22, 4004)),
        ):
            ids = [n for n, row in rows.items() if row["language"] == lang]
            old = summarize(data, ids, arm, "guided")
            new = summarize(data, ids, arm, "handoff")
            assert tuple(new[key] for key in ("first", "top5", "locator", "other")) == expected
            assert new["other"] < old["other"] and not new["lost"]
            assert not new["empty_to_wrong"] and new["wrong_only"] <= old["wrong_only"]
        assert [i for i in rows if not data[i, arm, "handoff"][0]] == [68]
