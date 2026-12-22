"""Fail closed on incomplete post-score comparisons, independent of any private evidence."""

import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent / "diagnostics"
SPEC = importlib.util.spec_from_file_location("paired_inputs", ROOT / "paired_inputs.py")
inputs = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(inputs)


def digest(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def sample(tmp_path):
    def emit(defect=None):
        assignments = {}
        trials = []
        results = tmp_path / "results.json"
        for slot, arm in [("oak", "A"), ("elm", "B")]:
            directory = tmp_path / "events" / slot
            source = {"src/mod.py": b"number = 1", "tests/test_mod.py": b"assert 1"}
            for rel, body in source.items():
                file = directory / "files" / rel
                file.parent.mkdir(parents=True)
                file.write_bytes(body)
            tests = {"tests/test_mod.py": digest(source["tests/test_mod.py"])}
            production = {"src/mod.py": digest(source["src/mod.py"])}
            present = dict(case="H01", arm=arm, start="base")
            assignments[slot] = present
            record = dict(
                case="H01",
                start="base",
                scope=[],
                tests=tests,
                production=production,
                files=production | tests,
                label=slot,
            )
            if arm == "B":
                if defect == "empty":
                    record.update(production={}, files=tests)
                elif defect == "scope":
                    record.update(scope=["outside"])
                elif defect == "wrong_case":
                    record.update(case="H02")
                elif defect == "wrong_start":
                    record.update(start="different")
                elif defect == "duplicate_arm":
                    present["arm"] = "A"
                elif defect == "missing_arm":
                    del assignments[slot]
                elif defect == "extra_file":
                    record["files"]["other"] = digest(b"other")
            encoded = json.dumps(record).encode()
            trials.append(dict(case="H01", arm=arm, delivery_sha256=digest(encoded)))
            if arm == "B" and defect == "missing_delivery":
                continue
            if arm == "B" and defect == "edited_delivery":
                encoded += b" "
            (directory / "delivery.json").write_bytes(encoded)
        assignments["dryprobe"] = {"case": "H01", "arm": "A", "start": "base"}
        if defect in ("src/mod.py", "tests/test_mod.py"):
            (tmp_path / "events" / "elm" / "files" / defect).write_bytes(b"updated")
        if defect == "swapped":
            trials.reverse()
            trials[0]["arm"], trials[1]["arm"] = "A", "B"
        (tmp_path / "map.json").write_text(json.dumps(assignments))
        results.write_text(json.dumps(dict(trials=trials)))
        return inputs.pair(tmp_path, "H01", "base", results=results)

    return emit


def test_both_arms_and_only_production_overlays(sample):
    data = sample()
    assert set(data) == {"oak", "elm"}
    for _, _, files in data.values():
        assert files == {"src/mod.py": b"number = 1"}


@pytest.mark.parametrize(
    "defect",
    [
        "empty",
        "scope",
        "wrong_case",
        "wrong_start",
        "duplicate_arm",
        "missing_arm",
        "extra_file",
        "missing_delivery",
        "edited_delivery",
        "src/mod.py",
        "tests/test_mod.py",
        "swapped",
    ],
)
def test_no_partial_or_changed_pair(sample, defect):
    with pytest.raises((AssertionError, FileNotFoundError)):
        sample(defect)


@pytest.mark.parametrize(
    "program", ["followup", "cache_clocks", "queue_orders", "repair_controls"]
)
def test_optimized_entry_points_are_refused(program):
    completed = subprocess.run(
        [sys.executable, "-I", "-B", "-O", ROOT / (program + ".py"), "--help"],
        capture_output=True,
        check=False,
        timeout=15,
    )
    assert completed.returncode != 0
    assert completed.stderr.strip() == b"Enable assertions"
