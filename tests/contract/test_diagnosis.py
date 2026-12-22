from inspect import cleandoc

import pytest
from pydantic import ValidationError

from cairn.evidence import markdown
from cairn.models import Draft, MemoryRecord
from cairn.safety import digest, sha
from tests.contract.test_models import payload, record


def details():
    source = payload()["sources"][0]
    return dict(
        kind="LESSON",
        sources=[
            dict(source, source_id="impl", kind="code", path="import.py"),
            dict(source, source_id="tests", kind="test", path="test_import.py"),
        ],
        diagnosis=dict(
            symptom="A retry created a second batch.",
            cause="The retry allocated a new identity.",
            regression="Two attempts after a timeout must share one batch.",
            cause_source_id="impl",
            test_source_id="tests",
        ),
    )


def test_older_canonical_lesson_request_storage_and_export_stay_byte_identical():
    # Hashes captured under d94dfb4 with the same contract fixture.
    old = record(kind="LESSON")
    assert (
        old.record_version == "0bcca9974553257fe86254f5583c9083dadb3d6e1505f3c2de0db32ad784a7f3"
    )
    assert (
        sha(old.markdown())
        == "6047c29f249cfb37fc2749a2f674648ccc08020f228cd350e7cbe8ffa4f57f2e"
    )
    assert (
        sha(markdown(old)) == "6429c1099c18ba39cfe56794630a21510eedbb55db629566d4963de50db2abff"
    )
    draft = old.model_dump(include=set(Draft.model_fields))
    assert digest(draft) == "fad88b81a4da7c1c52beddca50ed6b09d4818bc674932fde1e7e01a4d03ae158"
    assert "diagnosis" not in draft and old == MemoryRecord.parse(old.markdown())


@pytest.mark.parametrize(
    "change",
    [
        {"symptom": " "},
        {"regression": ""},
        {"cause": "  "},
        {"cause_source_id": "tests"},
        {"test_source_id": "impl"},
        {"cause_source_id": "invented"},
        {"test_source_id": "missing"},
        {"passed": True},
        {"validation_state": "trusted_run_verified"},
    ],
)
def test_diagnosis_rejects_missing_evidence_or_self_attestation(change):
    data = details()
    data["diagnosis"].update(change)
    with pytest.raises(ValidationError):
        record(**data)


def test_diagnosis_is_versioned_and_searchable_and_limited_to_lessons():
    data = details()
    item = record(**data)
    assert item == MemoryRecord.parse(item.markdown())
    assert (
        cleandoc("""
        Symptom: A retry created a second batch.

        Cause: The retry allocated a new identity.

        Regression check: Two attempts after a timeout must share one batch.
    """)
        in markdown(item).decode()
    )
    data["diagnosis"]["cause"] = "A subsequent attempt regenerated the ID."
    assert item.record_version != record(**data).record_version
    for kind in ("BUSINESS_RULE", "ARCHITECTURE_DECISION", "IMPLEMENTATION_FACT"):
        with pytest.raises(ValidationError):
            record(**dict(data, kind=kind))
    with pytest.raises(ValidationError):
        record(**data, conditions=[])
