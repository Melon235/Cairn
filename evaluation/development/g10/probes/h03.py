"""Test comparison and isolation in both directions and a contended append."""

import json
import multiprocessing as mp

import pytest
from benchmarks.datasets.open_ragbench import DatasetAdapterError, OpenRagBenchAdapter
from benchmarks.environment.isolation import IsolationError, validate_isolation
from benchmarks.runners.manifests import CaseStatus, RunLedger, validate_comparison
from stage9.test_isolation import config
from stage9.test_runs import manifest, observation
from stage9.test_snapshot_adapter import snapshot

FACTORS = {
    "runtime_fingerprint": "changed-runtime",
    "pipeline_fingerprint": "changed-pipeline",
    "corpus_profile": "NEGATIVE_ONLY_CORPUS",
}


@pytest.mark.parametrize("factor", list(FACTORS))
@pytest.mark.parametrize("second", [*FACTORS, "web_policy", None])
def test_factor_must_change_alone(factor, second):
    values = {factor: FACTORS[factor]}
    if second:
        if second == factor:
            values.clear()
        else:
            values[second] = FACTORS.get(second, "ON")
    result = validate_comparison(
        manifest(), manifest(run_id="other", **values), declared_factor=factor
    )
    assert result.accepted == (second is None)
    assert bool(result.reasons) == (second is not None)


@pytest.mark.parametrize("directory", ["knowledge_directory", "artifact_root"])
@pytest.mark.parametrize("relation", ["equal", "parent", "child", "other"])
def test_marker_tree_overlap(directory, relation, tmp_path):
    base = tmp_path / "benchmark_owned" / "prod"
    target = {
        "equal": base,
        "parent": base.parent,
        "child": base / "data",
        "other": base.with_name("prod-backup"),
    }[relation]
    cfg = config(tmp_path, **{directory: target})
    markers = (str(base / "nested" / ".."),)
    if relation == "other":
        validate_isolation(cfg, production_markers=markers)
    else:
        with pytest.raises(IsolationError):
            validate_isolation(cfg, production_markers=markers)


@pytest.mark.parametrize("setting", ["supported", "modality", "zero"])
def test_manifest_counts(setting, tmp_path):
    snapshot(tmp_path)
    p = tmp_path / "manifest.json"
    data = json.loads(p.read_text())
    if setting == "supported":
        data["supported_queries"] = 1
    elif setting == "modality":
        data["modality_counts"] = {"text": 2, "text-table": 1}
    else:
        data["modality_counts"]["text-table-image"] = 0
        data["supported_queries"] = 0
    p.write_text(json.dumps(data))
    if setting == "zero":
        assert OpenRagBenchAdapter(tmp_path).counts()["supported"] == 2
    else:
        with pytest.raises(DatasetAdapterError):
            OpenRagBenchAdapter(tmp_path)


def append_in_parallel(path, rendezvous, results):
    from g10_schedule import delay_reads

    delay_reads(path, rendezvous)
    rendezvous.wait(timeout=5)
    try:
        RunLedger(path).append(observation("same", CaseStatus.COMPLETED))
    except ValueError:
        results.put("rejected")
    else:
        results.put("ok")


def test_contending_appends_keep_one_complete_record_per_key(tmp_path):
    ctx = mp.get_context("fork")
    path = tmp_path / "runs.jsonl"
    first = observation("same", CaseStatus.COMPLETED, 1)
    RunLedger(path).append(first)
    latch = ctx.Barrier(2)
    results = ctx.Queue()
    workers = [
        ctx.Process(target=append_in_parallel, args=(path, latch, results)) for _ in range(2)
    ]
    try:
        for w in workers:
            w.start()
        for w in workers:
            w.join(6)
            assert w.exitcode == 0
        assert sorted(results.get(timeout=1) for _ in workers) == ["ok", "rejected"]
        assert RunLedger(path).read() == [first, observation("same", CaseStatus.COMPLETED)]
    finally:
        for w in workers:
            if w.is_alive():
                w.terminate()
                w.join()
        results.close()
