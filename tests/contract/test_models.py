import json
import subprocess
import sys

import pytest
from pydantic import ValidationError

from cairn.models import Applicability, Draft, MemoryRecord, Scope
from cairn.safety import canonical


def payload():
    return dict(
        kind="BUSINESS_RULE",
        title="导入",
        body="cafe\u0301\r\n---\r\n重试",
        sources=[
            dict(
                repo="shop",
                path="spec.md",
                source_id="src",
                kind="design_document",
                code_commit="1" * 40,
                content_sha256="2" * 64,
            )
        ],
        conditions=["Retry"],
        exceptions=["New batch"],
    )


def record(**values):
    return MemoryRecord.model_validate(
        {
            **payload(),
            "memory_id": "mem-001",
            "change_id": "change-001",
            "author": "tester",
            "lifecycle": "proposed",
            "validation_state": "source_checked",
            "applicability": {"channel": "workspace", "workspace_id": "dev"},
            "code_commit": "1" * 40,
            "created_at": "2026-01-01T00:00:00+00:00",
            **values,
        }
    )


def test_canonical_markdown_and_versions():
    item = record()
    assert item.body == "café\n---\n重试"
    assert item == MemoryRecord.parse(item.markdown())
    assert "record_version" not in item.markdown().decode()
    assert item.record_version == record(body=item.body).record_version
    changed = record(exceptions=["Reopened"])
    assert changed.memory_id == item.memory_id and changed.record_version != item.record_version
    assert canonical({"b": 1, "a": 2}) == canonical({"a": 2, "b": 1})
    with pytest.raises(ValueError):
        MemoryRecord.parse(item.markdown().removeprefix(b"---\n"))


@pytest.mark.parametrize(
    "field",
    [
        "accepted",
        "lifecycle",
        "storage_tier",
        "role",
        "approved_by",
        "validation_state",
        "memory_id",
        "record_version",
        "author",
    ],
)
def test_no_client_authority(field):
    with pytest.raises(ValidationError):
        Draft.model_validate({**payload(), field: "accepted"})


@pytest.mark.parametrize(
    "bad",
    [
        dict(kind="TICKET"),
        dict(lifecycle="active"),
        dict(memory_id="../secret"),
        dict(title=" "),
        dict(kind="LESSON", conditions=[]),
        dict(sources=[]),
        dict(relations=[dict(type="verified_by", target_id="x", source_ids=["unknown"])]),
    ],
)
def test_invalid_records(bad):
    with pytest.raises(ValidationError):
        record(**bad)


@pytest.mark.parametrize(
    "path",
    [
        "/",
        ".",
        "..",
        "a/../b",
        "a//b",
        "C:/Windows",
        r"a\b",
        ".git/refs/heads/foo",
        "a\nb",
        "a/./b",
    ],
)
def test_invalid_paths(path):
    with pytest.raises(ValidationError):
        Scope(paths=[path])


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(channel="main", workspace_id="dev"),
        dict(channel="workspace"),
        dict(channel="exact_code_snapshot", workspace_id="dev"),
    ],
)
def test_invalid_binding(kwargs):
    with pytest.raises(ValidationError):
        Applicability(**kwargs)


def test_machine_readable_contracts():
    out = subprocess.check_output([sys.executable, "-m", "cairn.cli", "schema"])
    schemas = json.loads(out)
    assert schemas["Draft"]["additionalProperties"] is False
    assert "lifecycle" not in schemas["Draft"]["properties"]
    assert "lifecycle" in schemas["MemoryRecord"]["required"]


def test_expanding_normalization_cannot_break_roundtrip():
    with pytest.raises(ValidationError):
        record(title="a" + "\u0344" * 150)
