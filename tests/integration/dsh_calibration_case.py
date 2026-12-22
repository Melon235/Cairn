"""Opt-in E16 scoring. Pin the labels before starting any candidate observations."""

import json
import os

from cairn.code import snapshot
from cairn.safety import sha
from evaluation.development.flash.calibration import LABELS, files, write_sources
from evaluation.development.flash.calibration_transport import adapt, preflight

from .dsh_probe_case import body, call, install, start

FROZEN = "035a9a2f4fa5546e34466479910cbc02d64fd2829695b469f326f499fb7697ef"


def compile_task(data):
    pred = data["predicate"]
    name = data["subject"]
    template = dict(key="current", predicate=pred, subject=name)
    policy = dict(
        schema=1,
        policy_id="calibration",
        project_id="shop",
        workspace_id="dev",
        roots=["src/cairn"],
        execution_mode="static" if data.get("static") else "isolated",
    )
    if data.get("exception"):
        template["exceptions"] = ["Needs independent approval"]
    group = dict(id="batch")
    targets = []
    if pred == "defines_symbol":
        template.update(path=data["path"])
        policy.update(roots=["src"], execution_mode="static")
    elif pred in ("tool_set_equals", "schema_equals"):
        group.update(adapter="mcp_inventory", endpoint_id="cairn_mcp_v1")
        template.update(expected=data["expected"], probe_group="batch")
    elif pred == "accepts_fixture":
        group.update(
            adapter="request_fixture",
            endpoint_id="cairn_change_request_v1",
            fixture_ids=[data["input"]],
        )
        template.update(expected="accepted", probe_group="batch")
    else:
        assert pred == "test_cases_pass"
        test_path = "tests/test_depot.py"
        targets = [
            dict(
                key="current",
                require_fresh=True,
                expected_cases=data["cases"],
                test=dict(
                    path=test_path,
                    runner="pytest",
                    symbol=name,
                    content_sha256=sha(files()[test_path]),
                ),
            )
        ]
        group.update(
            adapter="pytest_minimum", endpoint_id="pytest_v1", minimum_keys=["current"]
        )
        policy.update(test_roots=["tests"])
    if pred != "defines_symbol":
        policy["probe_groups"] = [group]
    if not targets:
        policy["claim_templates"] = [template]
    return policy, targets


def observe(service, repo, tmp_path, data, code):
    policy, targets = compile_task(data)
    request = dict(
        task="Check " + data["subject"],
        head=code.head_commit,
        snapshot=code.fingerprint,
        revision=service.store.head(),
        minimum=targets,
    )
    f, h = install(tmp_path, policy)
    key = os.urandom(32)
    plan = call(repo, f, h, "plan", request)["body"]
    receipts = []
    if plan["groups"]:
        job = start(plan, request)
        if targets:
            job.update(remaining_ms=30000)
        result = call(repo, f, h, "probe", job, key)
        assert result["ok"], result
        receipts.append(result["body"]["receipt"])
    seal = call(repo, f, h, "seal", dict(**body(plan, request), receipts=receipts), key)
    assert seal["ok"], seal
    review = seal["body"]
    (value,) = review["assessments"].values()
    assert value["status"] not in ("VERIFIED", "CONTRADICTED") or value["evidence"]
    return dict(
        observed=value["status"],
        reason=value["reason"],
        evidence=value["evidence"],
        attempts=len(receipts),
        disposition=review["disposition"],
    )


def test_sealed_calibration(tmp_path, repo, service):
    assert sha(LABELS.read_bytes()) == FROZEN
    batch = json.loads(LABELS.read_bytes())
    assert batch["sources"] == {k: sha(v) for k, v in files().items()}
    write_sources(repo)
    # The original frozen JSON-RPC service omitted the new discovery method and required
    # cache fields. Keep the original answers and verify the transport-only fixture change.
    if os.environ.get("CAIRN_CALIBRATION_ORIGINAL") != "1":
        assert (
            sha(adapt()) == "ab7ae250bd2f208b821079bbc30378300385e590113192e8db706174fd37a9c9"
        )
        preflight(repo)
    code = snapshot(repo)
    revision = service.store.head()
    output = []
    for row in batch["rows"]:
        features = {k: v for k, v in row.items() if k not in {"truth", "reason", "id"}}
        result = observe(service, repo, tmp_path, features, code)
        record = dict(id=row["id"], predicate=row["predicate"], expected=row["truth"], **result)
        output.append(record)
        print(json.dumps(record), flush=True)
    assert snapshot(repo).fingerprint == code.fingerprint and revision == service.store.head()
    decisive = [r for r in output if r["observed"] in {"VERIFIED", "CONTRADICTED"}]
    assert len(output) == 40 and len(decisive) >= 27
    assert all(row["observed"] == row["expected"] for row in decisive)
