"""The final answer is an operator-selected projection of one well-defined question."""

import json

import pytest
from pydantic import ValidationError

from cairn.claims import PolicyManifest


def policy(scope="definition"):
    data = dict(
        schema=1,
        policy_id="billing",
        project_id="shop",
        workspace_id="dev",
        roots=["pkg"],
        claim_templates=[
            dict(key="entry", predicate="defines_symbol", path="pkg/api.py", subject="price")
        ],
        final_answer=dict(entry_key="entry", scope=scope, citation="required"),
    )
    if scope != "definition":
        data.update(
            test_roots=["tests"],
            execution_mode="isolated",
            probe_groups=[
                dict(
                    id="run",
                    adapter="pytest_minimum",
                    endpoint_id="pytest_v1",
                    minimum_keys=["public"],
                )
            ],
        )
    return data


def validate(data):
    return PolicyManifest.model_validate_json(json.dumps(data))


@pytest.mark.parametrize("scope", ["definition", "checks", "repair"])
def test_valid_and_optional(scope):
    data = policy(scope)
    assert validate(data).final_answer.scope == scope
    data.pop("final_answer")
    assert validate(data).final_answer is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("entry_key", "absent"),
        ("scope", "guess"),
        ("scope", "checks"),
        ("citation", "optional"),
        ("answer", "YES"),
        ("entry", "pkg/override.py"),
    ],
)
def test_no_inference_from_untrusted_fields(field, value):
    data = policy()
    data["final_answer"][field] = value
    with pytest.raises(ValidationError):
        validate(data)


@pytest.mark.parametrize(
    "fields",
    [
        {"expected": False},
        {"requirement": "advisory"},
        {"requirement": "must_hold"},
        {"modality": "PLANNED"},
        {"conditions": {"when": "sometimes"}},
        {"exceptions": ["conditional"]},
    ],
)
def test_no_ambiguous_definition(fields):
    data = policy()
    data["claim_templates"][0].update(fields)
    with pytest.raises(ValidationError):
        validate(data)


def test_single_isolated_check():
    data = policy("repair")
    data["execution_mode"] = "static"
    with pytest.raises(ValidationError):
        validate(data)
    data["execution_mode"] = "isolated"
    data["probe_groups"][0]["minimum_keys"].append("second")
    with pytest.raises(ValidationError):
        validate(data)
    data["final_answer"]["scope"] = "definition"
    with pytest.raises(ValidationError):
        validate(data)


def test_read_set_binds_at_most_six_distinct_other_files():
    data = policy("repair")
    extra = [f"source{n}" for n in range(7)]
    data["claim_templates"].extend(
        dict(key=k, predicate="defines_symbol", path=f"pkg/{k}.py", subject=k) for k in extra
    )
    data["final_answer"]["read_keys"] = extra[:6]
    assert validate(data).final_answer.read_keys == tuple(extra[:6])
    for invalid in (extra, ["source0", "source0"], ["entry"], ["unknown"], ["pkg/api.py"]):
        data["final_answer"]["read_keys"] = invalid
        with pytest.raises(ValidationError):
            validate(data)
    data["final_answer"]["read_keys"] = ["source0"]
    for fields in [
        {"path": "pkg/api.py"},
        {"requirement": "advisory"},
        {"expected": False},
        {"modality": "SHOULD"},
        {"path": "external/guard.py"},
    ]:
        item = data["claim_templates"][1]
        data["claim_templates"][1] = item | fields
        with pytest.raises(ValidationError):
            validate(data)
        data["claim_templates"][1] = item
