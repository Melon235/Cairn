"""Read both sealed submissions for one post-run comparison before running tests."""

import hashlib
import json
from pathlib import Path

RESULTS = Path(__file__).resolve().parents[1] / "results.json"


def read(path):
    return json.loads(path.read_bytes())


def pair(evidence, ident, start, *, results=RESULTS):
    if not __debug__:
        raise RuntimeError("Enable assertions to run G12 diagnostics")
    by_slot = {
        slot: assignment
        for slot, assignment in read(evidence / "map.json").items()
        if assignment["case"] == ident and not slot.startswith("dry")
    }
    trials = [row for row in read(results)["trials"] if row["case"] == ident]
    expected = {row["arm"]: row["delivery_sha256"] for row in trials}
    assert len(trials) == len(by_slot) == len(set(expected.values())) == 2
    assert set(expected) == {v["arm"] for v in by_slot.values()} == {"A", "B"}
    paired = {}
    for slot, info in by_slot.items():
        assert slot.isalpha() and slot not in {"start", "reference", "equivalent"}
        directory = evidence / "events" / slot
        path = directory / "delivery.json"
        assert path.resolve() == path
        raw = path.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == expected[info["arm"]]
        record = json.loads(raw)
        assert record["case"] == ident and info["start"] == record["start"] == start
        assert not record["scope"] and record["production"] and record["tests"]
        assert record["production"].keys().isdisjoint(record["tests"])
        assert record["files"] == record["production"] | record["tests"]
        production = {}
        for rel, sha in record["files"].items():
            source = directory / "files" / rel
            assert source.resolve() == source and source.is_relative_to(directory / "files")
            body = source.read_bytes()
            assert hashlib.sha256(body).hexdigest() == sha
            if rel in record["production"]:
                production[rel] = body
        paired[slot] = (directory, record, production)
    return paired
