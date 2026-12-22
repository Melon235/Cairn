"""Design contract stays distinct from the nine public MCP tool schemas."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from cairn.server import TOOLS

DATA = Path(__file__).resolve().parents[2] / "evaluation/development/flash"


def test_verify_contract_examples():
    def validator(name):
        schema = json.loads((DATA / f"verify.{name}.schema.json").read_bytes())
        Draft202012Validator.check_schema(schema)
        return Draft202012Validator(schema)

    validators = {"input": validator("input"), "output": validator("result")}
    examples = json.loads((DATA / "verify.examples.json").read_bytes())
    assert len(examples) == 17 and sum(row["valid"] for row in examples) == 5
    for row in examples:
        assert validators[row["kind"]].is_valid(row["data"]) == row["valid"]
    assert sorted(TOOLS) == json.loads((DATA / "inventory.json").read_bytes())[-1]["tools"]


def test_runtime_examples_are_well_formed_but_require_host_checks():
    examples = json.loads((DATA / "verify.examples.json").read_bytes())
    cases = json.loads((DATA / "verify.runtime-cases.json").read_bytes())["cases"]
    assert len(cases) == 12
    for case in cases:
        assert examples[case["example_index"]]["valid"]
        assert case["additional_starts"] == 0
        assert not case["may_count_as_current_pass"]
