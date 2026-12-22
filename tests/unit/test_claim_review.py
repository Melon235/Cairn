"""E07 independent verdict matrix and E11 retained handoff semantics."""

import json
from pathlib import Path

import pytest

from cairn.binding import bind
from cairn.checks import CaseOutcome, CheckTarget
from cairn.claim_checks import plan_for_view
from cairn.claim_review import assess, review_delivery
from cairn.claims import (
    AcceptsFixture,
    Definition,
    FixtureBatch,
    FixtureResult,
    Group,
    Inventory,
    PlanInput,
    PolicyManifest,
    ProbeAttempt,
    SchemaEquals,
    ToolBatch,
    ViewPin,
)
from cairn.claims import (
    TestBatch as Batch,
)
from cairn.code import snapshot
from cairn.errors import CairnError
from cairn.handoff import HandoffRequest, plan_handoff
from cairn.probes import PROTOCOL
from cairn.safety import digest, sha

BASE = Path(__file__).resolve().parents[2]
DATA = BASE / "evaluation/development/flash/predicates.jsonl"
assert (
    sha(DATA.read_bytes()) == "00b864c52d7767f6aa934114546b60855a84b88182e223d6ae9070b41a5dd280"
)
SCENARIOS = [json.loads(line) for line in DATA.read_text().splitlines()]
D, HEAD = "a" * 64, "b" * 40
PIN = ViewPin(
    project_id="shop",
    workspace_id="dev",
    repo_id=D,
    head=HEAD,
    code_fingerprint=D,
    memory_revision=HEAD,
    scope_digest=D,
    rules_digest=D,
    runtime_digest=D,
    policy_digest=D,
    minimum_digest=D,
)
REQ = PlanInput(head=HEAD, snapshot=D, revision=HEAD, task="Check fee")
FILE = "tests/test_fee.py"
SRC = b"def test_fee(): pass\n"
CASES = tuple(sha(f"{FILE}::test_fee[{i}]".encode()) for i in range(3))


def minimum(key="fee", cases=CASES, **kw):
    return CheckTarget.model_validate(
        dict(
            key=key,
            expected_cases=cases,
            test=dict(path=FILE, runner="pytest", symbol="test_fee", content_sha256=sha(SRC)),
            **kw,
        )
    )


def approved(*specs, targets=(), adapter="mcp_inventory", fixtures=()):
    groups = (
        ()
        if not adapter
        else (
            Group(
                id="batch",
                adapter=adapter,
                minimum_keys=tuple(t.key for t in targets),
                fixture_ids=fixtures,
                endpoint_id={
                    "pytest_minimum": "pytest_v1",
                    "mcp_inventory": "cairn_mcp_v1",
                    "request_fixture": "cairn_change_request_v1",
                }[adapter],
            ),
        )
    )
    return PolicyManifest(
        schema=1,
        policy_id="approved",
        project_id="shop",
        workspace_id="dev",
        roots=("src",),
        test_roots=("tests",),
        execution_mode="isolated",
        claim_templates=specs,
        probe_groups=groups,
    )


def receipt(plan, result, ordinal=1, **updates):
    base = ProbeAttempt(
        plan_id=plan.plan_id,
        pin_id=plan.pin.pin_id,
        group_id="batch",
        attempt_id="attempt" + str(ordinal),
        ordinal=ordinal,
        outcome="OBSERVED" if result else "TIMEOUT",
        runtime_digest=D,
        input_digest=digest("one input"),
        elapsed_ms=10,
        result=result,
    )
    return base.model_copy(update=updates)


def report(cases=CASES, statuses=(), exit_code=0, collection_ok=True):
    return Batch(
        adapter="pytest_minimum",
        exit_code=exit_code,
        collection_ok=collection_ok,
        owners=(0,) * len(cases),
        outcomes=tuple(
            CaseOutcome(case=c, status=statuses[i] if statuses else "passed")
            for i, c in enumerate(cases)
        ),
    )


def static_case(repo, case):
    data = {
        "function": "def fee(): pass",
        "async": "async def fee(): pass",
        "class": "class fee: pass",
        "method": "class A:\n    def fee(self): pass",
        "absent": "def other(): pass",
        "wrong_kind": "class fee: pass",
        "reversed": "def fee(): pass",
        "other_file": "# no fee",
        "syntax": "def fee(: pass",
        "shadow": "def fee(): pass\nfee=3",
        "dynamic": "exec('fee=1')",
    }
    (repo / "src").mkdir()
    (repo / "src/elsewhere.py").write_text("def fee(): pass")
    if case in data:
        (repo / "src/fees.py").write_text(data[case])
    spec = Definition(
        key="fee",
        predicate="defines_symbol",
        path="src/fees.py",
        subject="A.fee" if case == "method" else "fee",
        kind={"async": "async_function", "class": "class"}.get(case, "function"),
        expected=case != "reversed",
    )
    return approved(spec, adapter=None), REQ, None


def inventory_case(case):
    names = {
        "single": ["a"],
        "two": ["a", "b"],
        "reverse": ["b", "a"],
        "with_underscore": ["a", "b_b"],
        "missing": ["a"],
        "only_extra": ["a", "b", "c"],
        "partial_extra": ["c"],
        "empty": [],
        "incomplete_pages": [],
    }.get(case, ["a", "b"])
    spec = Inventory(
        key="fee",
        predicate="tool_set_equals",
        subject="TOOLS",
        probe_group="batch",
        expected={"single": ("a",), "with_underscore": ("a", "b_b")}.get(case, ("a", "b")),
    )
    result = ToolBatch(
        adapter="mcp_inventory",
        tools=dict.fromkeys(names, D),
        protocol="other" if case == "wrong_protocol" else PROTOCOL,
        complete=case not in {"partial_extra", "incomplete_pages"},
    )
    return approved(spec), REQ, None if case in ("timeout", "not_run") else result


def schema_case(case):
    spec = SchemaEquals(
        key="fee", predicate="schema_equals", subject="fee", probe_group="batch", expected=D
    )
    tools = {"fee": "1" * 64 if case.startswith("changed") else D}
    if "two" in case:
        tools["other"] = D
    if "order" in case:
        tools = {"other": "b" * 64, **tools}
    if case == "not_seen":
        tools.pop("fee")
    result = ToolBatch(
        adapter="mcp_inventory",
        tools=tools,
        protocol="other" if case == "wrong_protocol" else PROTOCOL,
        complete="cursor" not in case,
    )
    return approved(spec), REQ, None if case in ("timeout", "unobserved") else result


def fixture_case(case):
    fixtures = ("modules-128", "modules-129")
    spec = AcceptsFixture(
        key="fee",
        predicate="accepts_fixture",
        subject="ChangeRequest.model_validate",
        probe_group="batch",
        expected="accepted" if case in ("all_accepted", "one_rejected") else "rejected",
        error_location=("operations", 0) if case.endswith("location") else None,
        error_type="value_error" if case.endswith("type") else None,
    )
    results = []
    for n, key in enumerate(fixtures):
        if case == "all_accepted" or (case in ("one_accepted", "one_rejected") and n == 0):
            results.append(FixtureResult(id=key, accepted=True))
        else:
            results.append(
                FixtureResult(
                    id="modules-1" if case == "bad_id" else key,
                    accepted=False,
                    error_type="other" if case == "other_type" else "value_error",
                    error_location=("field",)
                    if case == "other_location"
                    else ("operations", 0),
                )
            )
    policy = approved(spec, adapter="request_fixture", fixtures=fixtures)
    if case == "unapproved":
        policy = policy.model_copy(update={"execution_mode": "static"})
    return (
        policy,
        REQ,
        None
        if case in ("cancelled", "missing_result", "unapproved")
        else FixtureBatch(adapter="request_fixture", cases=tuple(results)),
    )


def test_case_data(case):
    expected = CASES[: {"one": 1, "two": 2}.get(case, 3)]
    targets = (minimum(cases=expected),)
    policy = approved(targets=targets, adapter="pytest_minimum")
    actual = {"no_cases": (), "failure_subset": CASES[:1], "reordered": CASES[::-1]}.get(
        case, expected
    )
    statuses = [{"all_skipped": "skipped", "error": "error"}.get(case, "passed")] * len(actual)
    if case in ("first", "second", "third", "failure_subset"):
        statuses[{"second": 1, "third": 2}.get(case, 0)] = "failed"
    return (
        policy,
        REQ.model_copy(update={"minimum": targets}),
        None if case == "not_run" else report(actual, statuses, int("failed" in statuses)),
    )


test_case_data.__test__ = False


@pytest.mark.parametrize(
    "row", SCENARIOS, ids=[f"{s['predicate']}-{s['case_id']}" for s in SCENARIOS]
)
def test_e07(tmp_path, row):
    pred, case = row["predicate"], row["case_id"]
    policy, request, result = {
        "defines_symbol": lambda c: static_case(tmp_path, c),
        "tool_set_equals": inventory_case,
        "schema_equals": schema_case,
        "accepts_fixture": fixture_case,
        "test_cases_pass": test_case_data,
    }[pred](case)
    plan = plan_for_view(tmp_path, policy, request, PIN)
    runs = ()
    if result is not None or case in ("timeout", "cancelled", "missing_result"):
        run = receipt(plan, result)
        if case in ("cancelled", "missing_result"):
            run = run.model_copy(
                update={"outcome": "CANCELLED" if case == "cancelled" else "INCOMPLETE"}
            )
        runs = (run,)
    results, conflicts = assess(plan, policy, request, runs)
    (item,) = plan.claims
    verdict = results[item.key]
    assert not conflicts and verdict.status == row["status"]
    if verdict.status != "UNKNOWN":
        (locator,) = verdict.evidence
        if pred == "defines_symbol":
            (anchor,) = item.dependency.anchors
            raw = (tmp_path / anchor.path).read_bytes()
            assert sha(raw) == anchor.file_sha256 and digest(anchor) == locator
            assert (
                sha(b"".join(raw.splitlines(True)[anchor.start - 1 : anchor.end]))
                == anchor.span_sha256
            )
        else:
            assert (
                digest(ProbeAttempt.model_validate_json(runs[0].model_dump_json())) == locator
            )
    print(
        json.dumps(
            dict(
                gate="E07",
                predicate=pred,
                case=case,
                status=verdict.status,
                reason=verdict.reason,
                evidence=verdict.evidence,
                coverage=verdict.coverage.model_dump(mode="json"),
            )
        )
    )


NEGATIVE = [
    "handoff",
    "empty",
    "absent",
    "skip",
    "failed",
    "error",
    "incomplete_collection",
    "extra",
    "wrong_id",
    "duplicate",
    "wrong_owner",
    "runtime",
    "pin",
    "plan",
    "timeout",
    "cancel",
    "latest_failed",
    "latest_skip",
    "latest_incomplete",
    "mixed",
    "no_inventory",
    "exit",
    "source_changed",
    "fresh_inherited",
]
POSITIVE = [
    "full",
    "fresh",
    "duplicate_key_source",
    "fresh_twin",
    "reverse",
    "recovered",
    "late_complete",
    "fresh_recovery",
]


@pytest.mark.parametrize("case", NEGATIVE + POSITIVE)
def test_e11(repo, tmp_path, case):
    (repo / "src").mkdir()
    (repo / "src/fees.py").write_text("def fee(): pass")
    (repo / "tests").mkdir()
    (repo / FILE).write_bytes(SRC if case != "source_changed" else SRC + b"# different\n")
    bound = bind(tmp_path / "cfg", tmp_path / "memory", repo, "shop", "dev")
    code = snapshot(repo)
    targets = (
        minimum(
            cases=() if case == "no_inventory" else CASES,
            require_fresh=case.startswith("fresh"),
        ),
    )
    if case in ("duplicate_key_source", "fresh_twin"):
        targets += (minimum(key="second"),)
    pin = PIN.model_copy(
        update=dict(
            head=code.head_commit,
            code_fingerprint=code.fingerprint,
            memory_revision=bound.store.head(),
        )
    )
    request = REQ.model_copy(
        update=dict(
            minimum=targets,
            head=pin.head,
            snapshot=pin.code_fingerprint,
            revision=pin.memory_revision,
        )
    )
    policy = approved(targets=targets, adapter="pytest_minimum")
    plan = plan_for_view(repo, policy, request, pin)
    assert len(plan.claims) == 1
    success = report()
    wrong = report(CASES[:-1] + (D,))
    failed = report(statuses=["passed", "failed", "passed"], exit_code=1)
    partial = report(CASES[:2])
    skip = report(statuses=["passed", "passed", "skipped"])
    attempts = [receipt(plan, success)]
    if case in {"handoff", "fresh_inherited"}:
        scope = dict(
            project_id="shop",
            workspace_id="dev",
            code_fingerprint=request.snapshot,
            runtime_fingerprint=D,
        )
        advice = plan_handoff(
            bound,
            HandoffRequest.model_validate(
                dict(
                    scope=scope,
                    task=request.task,
                    roots=policy.roots,
                    memory_revision=pin.memory_revision,
                    targets=targets,
                    minimum_keys=["fee"],
                    observations=[
                        dict(
                            scope=scope,
                            test=targets[0].test,
                            origin="handoff",
                            outcomes=success.outcomes,
                            exit_code=0,
                            evidence_sha256=D,
                        )
                    ],
                )
            ),
        )
        assert advice.minimum[0].action == "RUN" and advice.minimum[0].reason == (
            "HANDOFF_ONLY" if case == "handoff" else "FRESH_REQUIRED"
        )
        attempts = []
    elif case in ("timeout", "cancel"):
        attempts.append(
            receipt(plan, None, 2, outcome="TIMEOUT" if case == "timeout" else "CANCELLED")
        )
    elif case in ("runtime", "pin", "plan"):
        key = {"runtime": "runtime_digest", "pin": "pin_id", "plan": "plan_id"}[case]
        attempts.append(receipt(plan, success, 2, **{key: "f" * 64}))
    elif case in (
        "mixed",
        "latest_failed",
        "latest_skip",
        "latest_incomplete",
        "recovered",
        "late_complete",
        "fresh_recovery",
    ):
        first, second = {
            "mixed": (partial, report(CASES[2:])),
            "latest_failed": (success, failed),
            "latest_skip": (success, skip),
            "latest_incomplete": (success, partial),
            "late_complete": (partial, success),
        }.get(case, (failed, success))
        attempts = [receipt(plan, first), receipt(plan, second, 2)]
    elif case == "absent":
        attempts = []
    else:
        batch = {
            "empty": report(()),
            "skip": skip,
            "failed": failed,
            "error": report(statuses=["passed", "passed", "error"]),
            "incomplete_collection": report(collection_ok=False),
            "extra": report(CASES + (D,)),
            "wrong_id": wrong,
            "duplicate": report(CASES[:2] + CASES[:1]),
            "wrong_owner": success.model_copy(update={"owners": (0, 0, 1)}),
            "exit": report(exit_code=2),
            "reverse": report(CASES[::-1]),
        }.get(case, success)
        attempts = [receipt(plan, batch)]
    result = review_delivery(bound, plan, policy, request, tuple(attempts))
    assert (result.disposition == "CHECKED") == (case in POSITIVE)
    assert len(result.minimum) == len(targets)
    for row in result.minimum:
        assert (row.execution == "FULFILLED") == (case in POSITIVE)
        if case.startswith("fresh"):
            assert (row.action, row.reason) == ("RUN", "FRESH_REQUIRED")
        elif case in POSITIVE:
            assert row.action == "SATISFIED"
    if case in ("failed", "latest_failed"):
        assert result.disposition == "BLOCKED" and result.minimum[0].execution == "FAILED"
    if case == "source_changed":
        assert result.minimum[0].action == "REVIEW_SOURCE"
    print(
        json.dumps(
            dict(
                gate="E11",
                case=case,
                disposition=result.disposition,
                minimum=[r.model_dump(mode="json") for r in result.minimum],
                attempts=[a.outcome for a in attempts],
            )
        )
    )


@pytest.mark.parametrize(
    "case", ["duplicate_id", "duplicate_ordinal", "out_of_order", "foreign_group"]
)
def test_invalid_transcript(tmp_path, case):
    policy, request, batch = test_case_data("one")
    plan = plan_for_view(tmp_path, policy, request, PIN)
    first = receipt(plan, batch)
    second = receipt(plan, batch, 2)
    runs = {
        "duplicate_id": (first, second.model_copy(update={"attempt_id": first.attempt_id})),
        "duplicate_ordinal": (first, second.model_copy(update={"ordinal": 1})),
        "out_of_order": (second, first),
        "foreign_group": (first.model_copy(update={"group_id": "other"}),),
    }[case]
    with pytest.raises(CairnError, match="OBSERVATION_MISMATCH"):
        assess(plan, policy, request, runs)
