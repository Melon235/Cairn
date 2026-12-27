"""The real client counts are observations. This checks joins and denominators."""

import csv

import pytest

from cloud.codex.p20.client_report import PATH, summary, validate


def test_complete_and_bound():
    deliveries = validate()
    counts = summary(deliveries)
    assert len(deliveries) == 72 and counts["N"] == counts["G"] == counts["B"] == 24
    assert counts["checked"] == counts["NATIVE"] == 24
    assert all(
        deliveries[app, "G", stage]["route"] == deliveries[app, "B", stage]["route"]
        for app, _, stage in deliveries
    )


@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "repeat",
        "receipt",
        "digest",
        "request",
        "scope",
        "premature",
        "empty",
        "native",
        "detail",
        "arm",
        "width",
    ],
)
def test_detect_damaged_table(tmp_path, change):
    data = list(csv.reader(PATH.read_text().splitlines()))
    header, *rows = data
    b = next(i for i in rows if i[1:3] == ["B", "1"])
    n = next(i for i in rows if i[1] == "N")
    if change == "missing":
        rows.pop()
    elif change == "repeat":
        rows[-1] = b
    elif change == "receipt":
        b[-1] = "OFF"
    elif change == "digest":
        b[-2] = "0" * 64
    elif change == "request":
        b[3] = str(int(b[3]) + 1)
    elif change == "scope":
        b[4] = "NATIVE"
    elif change == "premature":
        b[4] = "CONTINUATION"
    elif change == "empty":
        b[5] = "0"
    elif change == "native":
        n[5] = "1"
    elif change == "detail":
        b[7] = "2"
    elif change == "arm":
        n[1] = "F"
    else:
        b.append("extra")
    bad = tmp_path / "bad.csv"
    with bad.open("w", newline="") as out:
        csv.writer(out).writerows([header, *rows])
    with pytest.raises(ValueError):
        validate(bad)
