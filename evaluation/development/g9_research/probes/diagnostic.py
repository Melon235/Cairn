"""Observe the diagnostic's public artifact using a local replay with no model calls."""

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from atlasrag.domain.observation import (
    ObservationStage,
    ObservedCandidate,
    ProductionObservation,
)
from benchmarks.diagnostic_retrieval import execute


def build_runtime():
    events = []
    query = SimpleNamespace(text="local", query_id="q", modality=SimpleNamespace(value="text"))

    async def replay(request):
        assert request.original_query == "local"
        for stage, rank in (
            (ObservationStage.DENSE, 1),
            (ObservationStage.BM25, 3),
            (ObservationStage.FUSION, 8),
            (ObservationStage.RERANKER, 11),
        ):
            rows = tuple(
                ObservedCandidate(
                    identity=f"c{i}",
                    rank=i,
                    score=1 / i,
                    document_id="gold" if i == rank else f"d{i}",
                )
                for i in range(1, 12)
            )
            events.append(
                ProductionObservation(stage=stage, status="OK", candidates=rows, latency_ms=2.5)
            )

    return SimpleNamespace(
        queries=[query],
        gold={"q": {"gold": 1}},
        observer=SimpleNamespace(events=events),
        local_runner=SimpleNamespace(run=replay),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stage", "rank"), [("DENSE", 1), ("BM25", 3), ("FUSION", 8), ("RERANKER", 11)]
)
async def test_stage_metrics_in_report(tmp_path, stage, rank):
    assert (
        await execute(argparse.Namespace(runtime_module=Path(__file__), output=tmp_path)) == 0
    )
    artifact = json.loads((tmp_path / "observations.json").read_bytes())
    (record,) = artifact["records"]
    actual = record["stages"][stage]
    assert actual["ranked_documents"][rank - 1] == "gold"
    assert actual["latency_ms"] == 2.5
    for k in (1, 5, 10):
        assert actual[f"hit{k}"] == float(rank <= k)
        if k > 1:
            assert actual[f"recall{k}"] == float(rank <= k)
    assert actual["mrr10"] == pytest.approx(1 / rank if rank <= 10 else 0)
