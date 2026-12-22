"""Three attempts have disjoint gold hits, different retry paths and independent strict hits."""

import pytest
from atlasrag.domain.observation import ObservationStage
from benchmarks.observation.artifacts import (
    ObservationArtifactError,
    StoredCandidate,
    validate_case_artifact,
)
from stage9.test_observation_artifacts import artifact, full_events


def retried():
    events = []
    for i in (1, 2, 3):
        for event in full_events():
            vals = {"attempt_index": i}
            if event.stage is ObservationStage.ANSWER and i != 3:
                continue
            if event.stage is ObservationStage.ROUTING and i != 3:
                vals["status"] = "RETRY_LOCAL"
            if event.stage in {
                ObservationStage.DENSE,
                ObservationStage.BM25,
                ObservationStage.FUSION,
                ObservationStage.RERANKER,
            }:
                vals["candidates"] = tuple(
                    StoredCandidate(
                        identity=f"{i}/{rank}", document_id=doc, rank=rank, score=1 / rank
                    )
                    for rank, doc in enumerate(("other", "other", f"d{i}"), 1)
                )
            events.append(event.model_copy(update=vals))
    return artifact(*events)


@pytest.mark.parametrize(
    "view", ["FIRST_LOCAL_ATTEMPT", "FINAL_LOCAL_ATTEMPT", "PER_ATTEMPT", None]
)
def test_replay_three_attempts(view):
    from benchmarks.metrics.replay import AttemptSelection, replay_case_metrics

    option = {"attempt_view": AttemptSelection(view)} if view else {}
    selection = view or "FINAL_LOCAL_ATTEMPT"
    result = replay_case_metrics(
        retried(), gold_documents={"d2": 1}, strict_evidence={"3/1": 1}, **option
    )
    assert result.attempt_view == AttemptSelection(selection)
    attempts = {
        "FIRST_LOCAL_ATTEMPT": {1},
        "FINAL_LOCAL_ATTEMPT": {3},
        "PER_ATTEMPT": {1, 2, 3},
    }[selection]
    assert len(result.stages) == 4 * len(attempts)
    assert {s.attempt_index for s in result.stages} == attempts
    for stage in result.stages:
        hits = int(stage.attempt_index == 2)
        assert stage.hit5 == stage.hit10 == stage.recall5 == stage.recall10 == hits
        assert stage.mrr10 == pytest.approx(0.5 * hits)
        assert stage.strict_metrics.recall == int(stage.attempt_index == 3)


@pytest.mark.parametrize("defect", ["route", "final", "gap", "view", "duplicate", "terminal"])
def test_reject_incoherent_sequence(defect):
    item = retried()
    events = list(item.observations)
    if defect == "route":
        events[6] = events[6].model_copy(update={"status": "ANSWER"})
    elif defect == "final":
        events[-2] = events[-2].model_copy(update={"status": "RETRY_LOCAL"})
    elif defect == "gap":
        del events[7:14]
    elif defect == "view":
        item = item.model_copy(update={"attempt_view": "LATEST_ANY"})
    elif defect == "duplicate":
        events.insert(9, events[8])
    elif defect == "terminal":
        events[-1] = events[-1].model_copy(update={"status": "FAILED"})
    with pytest.raises(ObservationArtifactError):
        validate_case_artifact(item.model_copy(update={"observations": tuple(events)}))


@pytest.mark.parametrize(
    "scenario", ["partial", "with_answer", "wrong_terminal", "safe", "unsafe"]
)
def test_technical_or_safe_failure_is_not_normal_success(scenario):
    item = artifact(*full_events())
    if scenario in {"safe", "unsafe"}:
        events = item.observations[:-1] + (
            item.observations[-1].model_copy(update={"status": "SAFE_FAILURE"}),
        )
        item = item.model_copy(
            update={"observations": events, "terminal_outcome": "SAFE_FAILURE"}
        )
    else:
        events = item.observations[:2]
        if scenario == "with_answer":
            events += item.observations[-1:]
        item = item.model_copy(
            update={
                "case_status": "TECHNICAL_FAILURE",
                "terminal_outcome": "SUCCESS"
                if scenario == "wrong_terminal"
                else "TECHNICAL_FAILURE",
                "observations": events,
            }
        )
    if scenario in {"partial", "safe"}:
        validate_case_artifact(item)
    else:
        with pytest.raises(ObservationArtifactError):
            validate_case_artifact(item, allow_safe_failure=scenario != "unsafe")


def test_independent_cutoffs_and_stages():
    from math import log2

    from benchmarks.metrics.replay import replay_case_metrics

    item = artifact(*full_events())
    ranks = {
        ObservationStage.DENSE: 5,
        ObservationStage.BM25: 6,
        ObservationStage.FUSION: 10,
        ObservationStage.RERANKER: 11,
    }
    events = []
    for event in item.observations:
        if event.stage in ranks:
            rows = tuple(
                StoredCandidate(
                    identity=str(i),
                    document_id="match" if i == ranks[event.stage] else f"other{i}",
                    rank=i,
                    score=1 / i,
                )
                for i in range(1, 12)
            )
            event = event.model_copy(update={"candidates": rows})
        events.append(event)
    replay = replay_case_metrics(
        item.model_copy(update={"observations": tuple(events)}), gold_documents={"match": 1}
    )
    assert {entry.stage for entry in replay.stages} == set(ranks)
    for entry in replay.stages:
        k = ranks[entry.stage]
        assert entry.hit5 == entry.recall5 == int(k <= 5)
        assert entry.hit10 == entry.recall10 == int(k <= 10)
        assert entry.mrr10 == pytest.approx(1 / k if k <= 10 else 0)
        assert entry.ndcg10 == pytest.approx(1 / log2(k + 1) if k <= 10 else 0)


def test_missing_document_is_not_silently_filtered():
    from benchmarks.metrics.replay import ranked_units

    item = artifact(*full_events())
    first = item.observations[0].model_copy(
        update={"candidates": (StoredCandidate(identity="orphan", rank=1),)}
    )
    with pytest.raises(ObservationArtifactError):
        ranked_units(
            item.model_copy(update={"observations": (first, *item.observations[1:])}),
            ObservationStage.DENSE,
            attempt_index=1,
        )


def test_duplicate_does_not_displace_different_query(tmp_path):
    from benchmarks.observation.artifacts import read_case_artifacts, write_case_artifact

    f = tmp_path / "observations.jsonl"
    item = retried()
    other = item.model_copy(update={"query_id": "another"})
    write_case_artifact(f, item)
    write_case_artifact(f, other)
    with pytest.raises(ObservationArtifactError):
        write_case_artifact(f, item)
    assert [v.query_id for v in read_case_artifacts(f)] == [item.query_id, "another"]


def race_writer(path, item, barrier, read_barrier, results):
    """Schedule two ordinary filesystem reads close together where possible."""
    from benchmarks.observation.artifacts import write_case_artifact
    from g10_schedule import delay_reads

    delay_reads(path, read_barrier)
    barrier.wait(timeout=5)
    try:
        write_case_artifact(path, item)
    except ObservationArtifactError:
        results.put("duplicate")
    else:
        results.put("inserted")


def test_contended_appends_recheck_the_same_key_after_waiting(tmp_path):
    import multiprocessing as mp

    from benchmarks.observation.artifacts import read_case_artifacts, write_case_artifact

    ctx = mp.get_context("fork")
    item = retried()
    path = tmp_path / "history.jsonl"
    write_case_artifact(path, item.model_copy(update={"query_id": "earlier"}))
    start, read, result = ctx.Barrier(2), ctx.Barrier(2), ctx.Queue()
    workers = [
        ctx.Process(target=race_writer, args=(path, item, start, read, result))
        for _ in range(2)
    ]
    try:
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(8)
            assert worker.exitcode == 0
        assert sorted(result.get(timeout=1) for _ in workers) == ["duplicate", "inserted"]
        assert [r.query_id for r in read_case_artifacts(path)] == ["earlier", item.query_id]
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
                worker.join()
        result.close()
