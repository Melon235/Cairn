"""Extra cutoff and duplicate-document checks at the public diagnostic output."""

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

DOCS = ["a", "a", "b", "c", "d", "g1", "e", "f", "h", "i", "g2", "g3"]


def build_runtime():
    events = []
    query = SimpleNamespace(
        text="atlas", query_id="two", modality=SimpleNamespace(value="text")
    )

    async def replay(request):
        assert request.original_query == "atlas"
        events.append(
            ProductionObservation(
                stage=ObservationStage.FUSION,
                status="OK",
                candidates=tuple(
                    ObservedCandidate(identity=f"c{i}", rank=i, score=1 / i, document_id=doc)
                    for i, doc in enumerate(DOCS, 1)
                ),
                latency_ms=7.25,
            )
        )

    return SimpleNamespace(
        queries=[query],
        gold={"two": {"g1": 1, "g2": 1, "g3": 1}},
        observer=SimpleNamespace(events=events),
        local_runner=SimpleNamespace(run=replay),
    )


@pytest.mark.asyncio
async def test_distinct_documents_at_five_and_ten(tmp_path):
    assert (
        await execute(argparse.Namespace(runtime_module=Path(__file__), output=tmp_path)) == 0
    )
    data = json.loads((tmp_path / "observations.json").read_bytes())
    stage = data["records"][0]["stages"]["FUSION"]
    assert "ndcg10" in stage
    assert stage["ranked_documents"] == DOCS
    assert stage["latency_ms"] == 7.25
    assert [stage[f"hit{k}"] for k in [1, 5, 10]] == [0, 1, 1]
    assert stage["recall5"] == pytest.approx(1 / 3)
    assert stage["recall10"] == pytest.approx(2 / 3)
    assert stage["mrr10"] == pytest.approx(1 / 5)
