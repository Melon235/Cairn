"""Executable calibration for static verification and scoped decisions."""

import json

import pytest
from pydantic import ValidationError

from cairn.claim_checks import activated, compare_scoped, plan_for_view
from cairn.claim_dependencies import Sources, affected_keys, decide_refresh
from cairn.claim_refresh import PriorView, difference, summarize
from cairn.claims import (
    Assessment,
    ClaimCheckPlan,
    Coverage,
    Definition,
    Match,
    PlanInput,
    PlannedClaim,
    PolicyManifest,
    ViewPin,
)
from cairn.context import TaskScope
from cairn.dsh_assess import check_json, load_policy, present_plan
from cairn.errors import CairnError
from cairn.safety import digest

D = "a" * 64
HEAD = "b" * 40
SPEC = Definition(
    key="guard", subject="guard", predicate="defines_symbol", path="src/limits.py"
)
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
REQUEST = PlanInput(task="Check refund", head=HEAD, snapshot=D, revision=HEAD)


def policy(*specs):
    return PolicyManifest(
        schema=1,
        policy_id="test",
        project_id="shop",
        workspace_id="dev",
        roots=("src",),
        claim_templates=specs,
    )


def test_structured_read_keys_must_actually_be_active(tmp_path):
    helper = Definition(
        key="sibling",
        subject="cost",
        predicate="defines_symbol",
        path="src/cost.py",
        match=Match(all_terms=("price",)),
    )
    body = policy(SPEC, helper).model_dump(by_alias=True)
    body["final_answer"] = dict(entry_key="guard", scope="definition", citation="empty")
    base = PolicyManifest.model_validate(body)
    plan = plan_for_view(tmp_path, base, REQUEST, PIN)
    assert "read_keys" not in present_plan(plan, base)["final_answer"]
    body["final_answer"]["read_keys"] = ("sibling",)
    strict = PolicyManifest.model_validate(body)
    with pytest.raises(CairnError) as caught:
        present_plan(plan_for_view(tmp_path, strict, REQUEST, PIN), strict)
    assert caught.value.code == "INVALID_REQUEST"
    active = REQUEST.model_copy(update={"task": "Check price"})
    result = present_plan(plan_for_view(tmp_path, strict, active, PIN), strict)
    assert result["final_answer"]["read_keys"] == ["sibling"]


@pytest.mark.parametrize(
    "code,expected",
    [
        ("def guard(): pass", "VERIFIED"),
        ("class guard: pass", "CONTRADICTED"),
        ("def missing(): pass", "CONTRADICTED"),
        ("def guard(:", "UNKNOWN"),
        ("from other import guard", "UNKNOWN"),
        ("from other import *", "UNKNOWN"),
        ("if ok:\n    def guard(): pass", "UNKNOWN"),
        ("def guard(): pass\nguard=None", "UNKNOWN"),
        ("exec('def guard(): pass')", "UNKNOWN"),
        ("x=1\n" * 300000, "UNKNOWN"),
    ],
)
def test_static_is_bounded_and_conservative(code, expected):
    source = Sources(lambda path: code.encode(), ("src",))
    dep, out = source.definition(SPEC)
    assert out.status == expected
    if expected != "UNKNOWN":
        assert out.evidence == (digest(dep.anchors[0]),)
        assert dep.resolved and out.coverage.complete


def test_only_approved_private_files(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir(mode=0o700)
    path = tmp_path / "policy.json"
    path.write_text(policy(SPEC).model_dump_json(by_alias=True))
    path.chmod(0o600)
    p, key = load_policy(path, repo)
    assert p.claim_templates[0] == SPEC
    for error in (
        dict(schema=True),
        dict(extra=1),
        dict(roots=["../bad"]),
        dict(schema=2),
        dict(
            claim_templates=[
                dict(key="x", predicate="defines_symbol", subject="x", path="tests/no.py")
            ]
        ),
    ):
        data = json.loads(path.read_bytes())
        data.update(error)
        raw = json.dumps(data).encode()
        with pytest.raises(ValueError):
            check_json(raw)
            PolicyManifest.model_validate_json(raw)
    with pytest.raises(ValueError):
        check_json(b'{"schema":1,"schema":1}')
    with pytest.raises(CairnError):
        load_policy(path, repo, "f" * 64)
    with pytest.raises(CairnError):
        load_policy(path, tmp_path)
    link = tmp_path / "alias"
    link.symlink_to(path)
    with pytest.raises(CairnError):
        load_policy(link, repo)
    path.chmod(0o644)
    with pytest.raises(CairnError):
        load_policy(path, repo, key)


def test_match_never_expands_scope():
    spec = SPEC.model_copy(
        update={
            "match": Match(
                all_terms=("refund",), scope=TaskScope(modules=("ledger",), concepts=("trade",))
            )
        }
    )
    assert not activated(spec, REQUEST)
    req = REQUEST.model_copy(update={"scope": TaskScope(modules=("ledger",))})
    assert not activated(spec, req)
    req = req.model_copy(update={"scope": spec.match.scope})
    assert activated(spec, req)
    assert not activated(spec, req.model_copy(update={"task": "refunds in ledger"}))


def test_definition_no_import_or_persistent_changes(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/limits.py").write_text("raise AssertionError()\ndef guard(): return 0\n")
    excess = tuple(SPEC.model_copy(update={"key": f"test{i}"}) for i in range(10))
    plan = plan_for_view(tmp_path, policy(*excess), REQUEST, PIN)
    assert len(plan.claims) == 8 and not plan.groups and plan.omissions == ("test8", "test9")
    assert all(c.assessment.status == "VERIFIED" for c in plan.claims)
    assert not (tmp_path / "src/__pycache__").exists()
    assert not plan_for_view(tmp_path, policy(), REQUEST, PIN).claims
    with pytest.raises(ValidationError):
        policy(SPEC, SPEC)
    with pytest.raises(ValidationError):
        Coverage(complete=True, checked=0, expected=0)
    with pytest.raises(ValidationError):
        Assessment(status="VERIFIED", freshness="CURRENT", evidence=(D,))


SERVER = b"""from .models import Entry
TOOLS = {"serve": (Entry, "Help")}
async def serve():
    schemas = {k: v[0].model_json_schema() for k,v in TOOLS.items()}
    async def list_tools(): return list(TOOLS)
"""
MODEL = b"""from .limits import Value
class Entry:
    value: Value
    def validate(self): return self.value < 4
"""
LIMIT = b"class Value:\n    x: int\ndef guard(): pass\n"


@pytest.mark.parametrize("variant", range(3))
@pytest.mark.parametrize(
    "change",
    [
        "lines",
        "signature",
        "nested",
        "validator",
        "insert",
        "delete",
        "rename",
        "cycle",
        "dynamic",
        "untracked",
        "runtime",
        "rules",
    ],
)
def test_incremental_equals_clean_for_36_transitions(change, variant):
    before = {"src/server.py": SERVER, "src/models.py": MODEL, "src/limits.py": LIMIT}
    after = before.copy()
    digit = str(variant + 5).encode()
    delta = {}
    match change:
        case "lines":
            after["src/limits.py"] = b"\n" * (variant + 1) + LIMIT
        case "signature":
            after["src/limits.py"] = LIMIT.replace(b"guard()", b"guard(i=" + digit + b")")
        case "nested":
            after["src/limits.py"] = LIMIT.replace(b"x: int", b"x" + digit + b": str")
        case "validator":
            after["src/models.py"] = MODEL.replace(b"< 4", b"< " + digit)
        case "insert":
            after["src/server.py"] = SERVER.replace(
                b'{"serve"', b'{"new' + digit + b'": (Entry,""), "serve"'
            )
        case "delete":
            after.pop(("src/server.py", "src/models.py", "src/limits.py")[variant])
        case "rename":
            after["src/other" + str(variant) + ".py"] = after.pop("src/limits.py")
        case "cycle":
            after["src/limits.py"] = b"from .models import Entry\n" + LIMIT.replace(
                b"x: int", b"x" + digit + b": Entry"
            )
        case "dynamic":
            after["src/models.py"] = MODEL.replace(
                b"Value\n    def", b"__import__('p" + digit + b"')\n    def"
            )
        case "untracked":
            after[f"src/untracked{variant}.py"] = b"def f(): pass"
        case "runtime":
            delta["runtime_digest"] = digest(variant)
        case "rules":
            delta["rules_digest"] = digest(variant)
    if before != after:
        delta["code_fingerprint"] = digest({p: val.hex() for p, val in after.items()})
    assert PIN.model_copy(update=delta).pin_id != PIN.pin_id

    def project(sources):
        return {
            "definition": sources.definition(SPEC)[0],
            "public": sources.projection("src/server.py", "serve"),
            "contract": sources.projection("src/server.py", "serve", behavior=True),
            "table": sources.projection("src/server.py", None),
        }

    old = Sources(before.__getitem__, ("src",))
    original = project(old)
    inc = Sources(after.__getitem__, ("src",), prior=old)
    fast = project(inc)
    fresh = project(Sources(after.__getitem__, ("src",)))
    assert fast == fresh
    impacted = affected_keys(
        original, fast, {p for p in set(before) | set(after) if before.get(p) != after.get(p)}
    )
    assert {k for k in fresh if fresh[k] != original[k]} <= impacted

    # Exercise what actually crosses the host boundary, including the minimum.
    def full(sources, facets, pin):
        items = [
            PlannedClaim(
                key=key,
                version=D,
                predicate="defines_symbol" if key == "definition" else "schema_equals",
                subject=key,
                requirement="answer",
                dependency=dep,
                assessment=sources.definition(SPEC)[1] if key == "definition" else Assessment(),
            )
            for key, dep in facets.items()
        ]
        items.append(
            PlannedClaim(
                key="minimum",
                version=D,
                predicate="test_cases_pass",
                subject="suite",
                requirement="must_hold",
                group="tests",
                minimum_keys=("suite",),
            )
        )
        return ClaimCheckPlan(
            pin=pin, claims=tuple(items), groups=("tests",), omissions=("older",)
        )

    previous = summarize(full(old, original, PIN))
    prior = PriorView.model_validate_json(previous.model_dump_json())
    latest = full(inc, fast, PIN.model_copy(update=delta))
    independent = full(Sources(after.__getitem__, ("src",)), fresh, latest.pin)
    current = summarize(latest)
    changes = difference(prior, current, PIN.code_fingerprint, latest)
    assert changes.fresh == ("minimum",) and changes.actions["minimum"] == "RECHECK"
    assert latest == independent and latest.plan_id == independent.plan_id
    assert summarize(independent) == current and latest.omissions == ("older",)
    if change in ("rules", "runtime"):
        assert changes.kind == "FULL"
    else:
        assert changes.kind == "DIFF"
        for key in ("public", "table", "contract"):
            assert changes.actions[key] == decide_refresh(original[key], fresh[key])
    if change in {"nested", "cycle"}:
        assert decide_refresh(original["public"], fast["public"]) == "RECHECK"
    elif change == "lines":
        assert decide_refresh(original["definition"], fast["definition"]) == "REBIND"
    elif change == "validator":
        assert decide_refresh(original["public"], fast["public"]) == "REBIND"
        assert decide_refresh(original["contract"], fast["contract"]) == "RECHECK"
    elif change == "insert":
        assert decide_refresh(original["table"], fast["table"]) == "RECHECK"
    elif change in {"dynamic", "rename", "delete"}:
        assert decide_refresh(original["public"], fast["public"]) == "UNKNOWN"
    print(
        json.dumps(
            dict(
                gate="E09",
                change=change,
                variant=variant,
                plan=latest.plan_id,
                full=independent.plan_id,
                impact=changes.model_dump(mode="json"),
            )
        )
    )


def test_prior_view_never_supplies_an_assessment(tmp_path):
    (tmp_path / "src").mkdir()
    path = tmp_path / SPEC.path
    path.write_text("def guard(): pass\n")
    start = plan_for_view(tmp_path, policy(SPEC), REQUEST, PIN)
    previous = summarize(start)
    path.write_text("def other(): pass\n")
    end = plan_for_view(
        tmp_path, policy(SPEC), REQUEST, PIN.model_copy(update={"code_fingerprint": digest(2)})
    )
    actual = summarize(end)
    for old in [None, previous.model_copy(update={"files": {}}), actual]:
        assert difference(old, actual, D, end).kind == "FULL"
    assert difference(previous, actual, D, end).actions == {"guard": "RECHECK"}
    assert start.claims[0].assessment.status == "VERIFIED"
    assert end.claims[0].assessment.status == "CONTRADICTED"
    assert "src/limits.py" not in previous.model_dump_json()


@pytest.mark.parametrize("index", range(8))
def test_conflicts_preserve_witnesses_and_exclude_exceptions(index):
    a = SPEC.model_copy(update={"conditions": {"version": str(index)}})
    b = a.model_copy(update={"key": "other", "expected": False, "modality": "SHOULD"})
    yes = Assessment(
        status="VERIFIED",
        reason="DEFINED",
        freshness="CURRENT",
        coverage=Coverage(checked=1, expected=1, complete=True),
        evidence=(D,),
    )
    no = yes.model_copy(update={"status": "CONTRADICTED"})
    states = {a.key: yes, b.key: no}
    (conflict,) = compare_scoped([a, b], {}, states)
    assert conflict.kind == "DEVIATION" and conflict.witnesses == (D,)
    boundary = (
        {"path": "src/else.py"},
        {"kind": "class"},
        {"subject": "other"},
        {"conditions": {"version": "other"}},
        {"modality": "PLANNED"},
        {"exceptions": ("release",)},
        {"match": Match(scope=TaskScope(paths=("a",)))},
        {"quantifier": "ALL"},
    )[index]
    control = compare_scoped([a, b.model_copy(update=boundary)], {}, states)
    assert not control
    print(
        json.dumps(
            dict(
                gate="E10",
                kind=conflict.kind,
                index=index,
                boundary=next(iter(boundary)),
                control=len(control),
            )
        )
    )


def test_conflict_scope_requires_current_sources_and_reviewable_conditions():
    current = SPEC
    rule = current.model_copy(update={"key": "other", "expected": False, "modality": "SHOULD"})
    yes = Assessment(
        status="VERIFIED",
        reason="DEFINED",
        freshness="CURRENT",
        coverage=Coverage(checked=1, expected=1, complete=True),
        evidence=(D,),
    )
    no = yes.model_copy(update={"status": "CONTRADICTED"})
    states = {current.key: yes, rule.key: no}
    (conflict,) = compare_scoped([current, rule], {}, states, "billing_owners")
    assert (conflict.left_version, conflict.right_version) == (current.version, rule.version)
    assert (
        conflict.owner == "billing_owners"
        and conflict.state == "OPEN"
        and len(conflict.comparable_scope) == 64
    )
    assert not compare_scoped(
        [c.model_copy(update={"exceptions": ("manual_review",)}) for c in (current, rule)],
        {},
        states,
    )
    stale = {**states, current.key: Assessment(reason="SOURCE_CHANGED")}
    assert not compare_scoped([current, rule], {}, stale)
    assert not compare_scoped(
        [current.model_copy(update={"modality": "SHOULD"}), rule], {}, stale
    )
    (both,) = compare_scoped(
        [current.model_copy(update={"modality": "SHOULD"}), rule], {}, states
    )
    assert both.kind == "INCOMPATIBLE_REQUIREMENTS"
