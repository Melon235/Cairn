"""Pair support, local attempts, repeated queries and public CSV rendering."""

import math

import pytest
from benchmarks.metrics import replay as m
from benchmarks.observation.artifacts import ObservationArtifactError as Err
from benchmarks.observation.artifacts import StoredCandidate
from benchmarks.reporting import report
from stage9.test_metric_replay import _attempt_artifact


def record(run, q="q", rep=0, docs=("t",), first=("z",), view="FINAL_LOCAL_ATTEMPT"):
    a = _attempt_artifact()
    inv = f"{run}-{q}-{rep}"
    out = []
    for e in a.observations:
        items = first if e.attempt_index == 1 else docs
        if isinstance(items, dict):
            items = items[e.stage.value] if e.stage in m.RANKING_STAGES else ()
        values = tuple(
            StoredCandidate(identity=f"c{i}", rank=i + 1, document_id=d)
            for i, d in enumerate(items)
        )
        out.append(e.model_copy(update=dict(invocation_id=inv, candidates=values)))
    return a.model_copy(
        update=dict(
            run_id=run,
            query_id=q,
            repetition_index=rep,
            invocation_id=inv,
            observations=tuple(out),
            attempt_view=view,
        )
    )


def compare(left=None, r=None, gold=None, **kw):
    return m.compare_runs(
        [record("a")] if left is None else left,
        [record("b")] if r is None else r,
        gold_documents={"q": {"t": 1}} if gold is None else gold,
        **kw,
    )


def test_declaration():
    with pytest.raises(Err):
        m.replay_case_metrics(
            _attempt_artifact(),
            gold_documents={"d1": 1},
            attempt_view=m.AttemptSelection.FIRST_LOCAL_ATTEMPT,
        )


def test_macro():
    left = [record("a", "q", 1, ("z",)), record("a"), record("a", "r", 0, ("z",))]
    right = [record("b", "r", 0, ("t",)), record("b"), record("b", "q", 1, ("t",))]
    gold = {"q": {"t": 1}, "r": {"t": 2}}
    rows = compare(left, right, gold, cutoffs=[2, 1])
    assert type(rows) is tuple and len(rows) == 32
    expected = [
        (s.value, k, f)
        for s in m.RANKING_STAGES
        for k in (1, 2)
        for f in ("hit", "recall", "mrr", "ndcg")
    ]
    assert [(r["stage"], r["k"], r["metric"]) for r in rows] == expected
    assert rows[0] == dict(
        stage="DENSE",
        k=1,
        metric="hit",
        queries=2,
        pairs=3,
        left=0.25,
        right=1.0,
        delta=0.75,
        wins=2,
        ties=0,
        losses=0,
    )
    assert rows == compare(left[::-1], right[::-1], gold, cutoffs=(1, 2))
    assert (
        report.render_paired_csv(rows[:1])
        == "stage,k,metric,queries,pairs,left,right,delta,wins,ties,losses\nDENSE,1,hit,2,3,0.250000,1.000000,0.750000,2,0,0\n"
    )


def test_grades():
    left = record(
        "a",
        docs={"DENSE": ("z", "z", "t", "a"), "BM25": ("t",), "FUSION": (), "RERANKER": ("a",)},
    )
    rows = compare([left], gold={"q": {"t": 3, "a": 1}}, cutoffs=[2])
    r = rows[3]
    assert r["left"] == pytest.approx((7 / math.log2(3)) / (7 + 1 / math.log2(3)))
    assert rows[1]["left"] == rows[2]["left"] == 0.5 and rows[0]["ties"] == 1
    assert rows[4]["left"] == 1 and rows[8]["left"] == 0
    assert rows[15]["wins"] == 1
    rev = compare([record("a")], [record("b", docs=())])
    assert rev[0]["losses"] == 1 and rev[0]["delta"] == -1


def test_first():
    view = m.AttemptSelection.FIRST_LOCAL_ATTEMPT
    rows = compare(
        [record("a", view=view.value)],
        [record("b", view=view.value, first=("t",))],
        attempt_view=view,
    )
    assert rows[0]["delta"] == 1 and rows[0]["k"] == 5 and rows[4]["k"] == 10


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(cutoffs=[0]),
        dict(cutoffs=(1, 1)),
        dict(cutoffs=[True]),
        dict(cutoffs=()),
        dict(attempt_view=m.AttemptSelection.PER_ATTEMPT),
        dict(attempt_view=m.AttemptSelection.FIRST_LOCAL_ATTEMPT),
        dict(gold={"q": {"t": False}}),
        dict(gold={"q": {"t": 4}}),
        dict(gold={"q": {"t": 0}}),
        dict(gold={"q": {"t": 1.0}}),
        dict(gold={"q": {"t": 1}, "spare": {"z": 1}}),
        dict(left=[]),
        dict(r=[record("a")]),
        dict(left=[record("a"), record("a")]),
        dict(r=[record("b", rep=1)]),
        dict(r=[record("b", docs=(" ",))]),
        dict(left=[record("a", view="FIRST_LOCAL_ATTEMPT")]),
        dict(r=[record("b").model_copy(update={"observation_status": "INTERRUPTED"})]),
        dict(left=[record("a").model_copy(update={"terminal_outcome": "SAFE_FAILURE"})]),
        dict(left=[record("a"), record("c", rep=1)], r=[record("b"), record("b", rep=1)]),
    ],
)
def test_reject(kwargs):
    with pytest.raises(Err):
        compare(**kwargs)
