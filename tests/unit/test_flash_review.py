"""E16 handover exercises. Synthetic decisions only, never recorded as acceptance."""

import csv
import io
import json
from zipfile import ZipFile

import pytest

from evaluation.development.flash.review import HEADER, compare, export, material, sha


def test_unlabelled_batch_is_deterministic_and_does_not_replace_old_files(tmp_path):
    z = tmp_path / "questions.zip"
    manifest = export(z)
    assert manifest["questions"] == 40
    assert manifest == export(tmp_path / "repeat.zip")
    with pytest.raises(FileExistsError):
        export(z)
    with ZipFile(z) as archive:
        assert archive.testzip() is None
        assert set(archive.namelist()) == {
            "README.md",
            "review.csv",
            "questions.json",
            "sources/src/cairn/__init__.py",
            "sources/src/cairn/server.py",
            "sources/src/cairn/changes.py",
            "sources/tests/test_depot.py",
        }
        data = json.loads(archive.read("questions.json"))
        for name in archive.namelist():
            if name.startswith("sources/"):
                assert data["sources"][name[8:]] == sha(archive.read(name))
        table = csv.DictReader(io.StringIO(archive.read("review.csv").decode("utf-8-sig")))
        assert table.fieldnames == list(HEADER)
        tasks = dict(data["questions"])
        for row in table:
            assert row["batch"] == manifest["batch"]
            assert not row["verdict"] and not row["evidence_or_gap"]
            task = tasks.pop(row["question"])
            assert task.keys().isdisjoint({"id", "truth", "reason", "observed", "evidence"})
        assert not tasks


def test_mismatches_are_visible_and_do_not_authorize_a_release(tmp_path):
    batch, _, _, lookup = material()
    path = tmp_path / "mock.csv"
    answers = [[batch, k, "UNKNOWN", "synthetic abstention"] for k in lookup]

    def run(values):
        with path.open("w", newline="", encoding="utf8") as f:
            w = csv.writer(f)
            w.writerow(HEADER)
            w.writerows(values)
        return compare(path)

    result = run(answers)
    assert result["incorrect_decisions"] == len(result["reference_disagreements"]) == 30
    assert result["correct_decisions"] == 0 and result["insufficient"] == 40
    assert "approved" not in result
    for invalid in [answers[:-1], [answers[1], *answers[1:]]]:
        with pytest.raises(ValueError):
            run(invalid)
    for index, value in enumerate(["stale", "missing", "PASS", " "]):
        variant = list(answers[0])
        variant[index] = value
        with pytest.raises(ValueError):
            run([variant, *answers[1:]])
