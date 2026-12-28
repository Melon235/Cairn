"""Keep the post-opening ranking comparison separate from installed measurements."""

from types import SimpleNamespace

import pytest

from cloud.codex.p21.core import Stop, load
from cloud.codex.p22 import ablation


def baseline():
    items = load(ablation.lab.HERE / "headings.json")["rows"]
    return [
        dict(
            n=r["n"],
            views={
                k: dict(original=r["J"], example=r["J"], same_files=True)
                for k in ablation.OPTIONS
            },
        )
        for r in items
    ]


def test_gains_and_losses_cannot_cancel_in_a_net_total():
    rows = baseline()
    positive = next(r for r in rows[12:] if r["views"]["filtered"]["original"] == 1)
    negative = next(r for r in rows[12:] if not r["views"]["filtered"]["original"])
    positive["views"]["filtered"].update(original=0, same_files=False)
    negative["views"]["filtered"].update(original=1, same_files=False)
    overall = ablation.summarize(rows)["packages"]["filtered"]
    assert overall["same_files"] == 16
    for depth in ("1", "3"):
        stats = overall[depth]
        assert stats["over_final"] == [negative["n"]]
        assert stats["under_final"] == [positive["n"]]
        assert stats["example_gains"] == stats["example_losses"] == 1


@pytest.mark.parametrize(
    "fault", ["missing", "duplicate", "scope", "rank", "baseline", "example", "shape", "bool"]
)
def test_reject_invalid_or_unpaired_views(fault):
    rows = baseline()
    view = rows[0]["views"]["filtered_title"]
    if fault == "missing":
        rows.pop()
    elif fault == "duplicate":
        rows[-1] = rows[0]
    elif fault == "scope":
        rows[11], rows[12] = rows[12], rows[11]
    elif fault == "rank":
        view["example"] = 4
    elif fault == "baseline":
        view.update(original=(view["original"] + 1) % 4, same_files=False)
    elif fault == "example":
        view["example"] = (view["original"] + 1) % 4
    elif fault == "shape":
        rows[0]["views"].pop("filtered")
    else:
        view["same_files"] = 1
    with pytest.raises(Stop):
        ablation.summarize(rows)


@pytest.mark.parametrize("message", ["Find api_record", "Please locate missing_value"])
def test_diagnostic_views_never_promote_a_sample_to_an_explicit_lookup(monkeypatch, message):
    seen = []

    def record(root, records, view, entries):
        seen.append(view)
        return "ABSENT", []

    monkeypatch.setattr(ablation.reports, "choices", record)
    query = message + "\nExample: find unrelated_symbol"
    result = ablation.project(None, [], query, SimpleNamespace(choices=record))
    assert all(not r for r in result.values())
    assert len(seen) == 4 and len(set(v.names for v in seen)) == 1
    assert seen[0].names == (message.split()[-1],)
    assert all(v == seen[0] for v in seen)


def test_only_the_ranking_body_receives_the_diagnostic_change(monkeypatch):
    seen = []

    def track(label):
        def record(root, records, view, entries):
            seen.append((label, view))
            return "REPORT", []

        return record

    monkeypatch.setattr(ablation.reports, "choices", track(True))
    query = "A long failure report about order processing\nBalance is wrong at checkout\nExample: find unrelated_symbol"
    ablation.project(None, [], query, SimpleNamespace(choices=track(False)))
    assert [v for v, _ in seen] == [True, False, True, False]
    assert all(view.report and not view.names and not view.excluded for _, view in seen)
    assert [("unrelated_symbol" in view.subject) for _, view in seen] == [
        False,
        False,
        True,
        True,
    ]
