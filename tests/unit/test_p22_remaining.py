"""Keep the last unused questions separate from the file-disjoint trial and its repeats."""

import pytest
from test_p22_unseen import pair, table

from cloud.codex.p21.core import Stop
from cloud.codex.p22 import paired, remaining, reservoir, sample, selection, unseen, verdict


def case(n):
    return dict(
        identity=f"q{n}",
        base=f"revision{n}",
        target=f"source{n}",
        text=f"Test exported_value on sample {n}",
        project=selection.DJ,
    )


@pytest.mark.parametrize("field", ["base", "text", "identity"])
def test_a_different_target_is_no_excuse_for_reusing_an_old_question(field):
    a, b, c, d = map(case, (1, 2, 3, 4))
    b[field] = a[field]
    c["target"] = a["target"]
    data, seen = remaining.choose([b, c, d], [a])
    assert sorted(r["identity"] for r in data) == ["q3", "q4"]
    assert {r["identity"]: v for r, v in zip(data, seen, strict=True)} == {"q3": 1, "q4": 0}
    assert (data, seen) == remaining.choose([d, c, b], [a])


@pytest.mark.parametrize("field", ["base", "text", "identity", "target"])
def test_do_not_arbitrarily_break_duplicate_ties(field):
    a, b = map(case, (1, 2))
    a[field] = b[field]
    with pytest.raises(Stop):
        remaining.choose([a, b], [])


def test_not_all_new_tasks_are_new_files():
    assert sum(remaining.FAMILIAR) == 9 and len(remaining.FAMILIAR) == 10
    assert len(remaining.projects()) == remaining.COUNT == 10
    assert len(reservoir.locks(remaining)) == 10
    assert set(reservoir.locks()).isdisjoint(reservoir.locks(remaining))
    assert remaining.INPUTS != sample.INPUTS and remaining.PLAN != sample.PLAN
    order = unseen.schedule(remaining)
    assert order == [(i, t) for t in ("original", "example", "missing") for i in range(1, 11)]
    assert len(unseen.schedule()) == 48
    with pytest.raises(Stop):
        unseen.schedule(object())
    with pytest.raises(Stop):
        reservoir.locks(object())


def data():
    sections = table()
    for rows in sections.values():
        del rows[10:]
        for n, (p, r) in enumerate(zip(remaining.projects(), rows, strict=True)):
            r["project"] = p
            r["files"] = remaining.FILES - 9 if not n else 1
    return sections


def test_complete_collection_cannot_be_substituted_in_either_direction():
    info = data()
    out = verdict.summarize(info, remaining)
    assert out["eligible"] and out["requests"] == 70 and out["actual_opens"] == 20
    assert out["probes"]["absent"] == 10 and out["probes"]["unchanged"] == 10
    assert out["ranges"]["django"]["counts"]["candidate"]["n"] == 4
    assert out["ranges"]["packages"]["counts"]["candidate"]["n"] == 6
    with pytest.raises(Stop):
        verdict.summarize(info)
    with pytest.raises(Stop):
        verdict.summarize(table(), remaining)
    with pytest.raises(Stop):
        paired.evaluate(dict(sample=sample.PLAN), {}, remaining)
    with pytest.raises(Stop):
        paired.evaluate(dict(sample=remaining.PLAN), {}, sample)


@pytest.mark.parametrize("kind", ["original", "example", "missing"])
def test_a_missing_position_breaks_the_whole_collection(kind):
    rows = data()
    rows[kind].pop()
    with pytest.raises(Stop):
        verdict.summarize(rows, remaining)


@pytest.mark.parametrize("defect", ["short", "missing", "excess", "event", "association"])
def test_the_new_upstream_pair_needs_its_own_counts_and_every_side(defect):
    group = [pair(i) for i in range(1, 5)]
    for row in group[:2]:
        row["defects"] = 1
        for item in row["pair"].values():
            item["events"].pop(0)
    assert paired.summary(group, remaining)["all_verified"]
    with pytest.raises(Stop):
        paired.summary(group)
    if defect == "short":
        group.pop()
    if defect == "missing":
        group[1]["controls"] -= 1
    if defect == "excess":
        group[1]["defects"] += 1
    if defect == "event":
        group[0]["pair"]["fixed"]["events"].pop()
    if defect == "association":
        group[0], group[-1] = group[-1], group[0]
    with pytest.raises(ValueError):
        paired.summary(group, remaining)
