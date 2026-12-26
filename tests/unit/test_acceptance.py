"""The upgrade plan is operator input, never a command or a bypass for minimum tests."""

import time
from pathlib import Path

import pytest

from cairn import acceptance
from cairn.acceptance import AcceptancePlan, _check, _previous
from cairn.errors import CairnError
from cairn.git import commit, git
from cairn.safety import canonical


def plan(*versions):
    return dict(
        schema=1,
        policy_sha256="1" * 64,
        previous_commit="a" * 40 if "previous" in versions else None,
        scenarios=[
            dict(
                key="flow",
                batches=[
                    dict(
                        version=name,
                        examples=[
                            dict(key=f"case{i}", request={"read": True}, expected={"value": 1})
                        ],
                    )
                    for i, name in enumerate(versions)
                ],
            )
        ],
    )


@pytest.mark.parametrize(
    "versions",
    [(), ("previous",), ("current", "previous"), ("other", "current"), ("current",) * 33],
)
def test_one_way_and_bounded(versions):
    with pytest.raises(ValueError):
        AcceptancePlan.model_validate_json(canonical(plan(*versions)))


@pytest.mark.parametrize(
    "change", ["missing", "unused", "duplicate", "case", "shell", "too-many"]
)
def test_no_unpinned_or_ambiguous_scenarios(change):
    data = plan("previous", "current")
    (case,) = data["scenarios"]
    if change == "missing":
        del data["previous_commit"]
    elif change == "unused":
        case["batches"].pop(0)
    elif change == "duplicate":
        data["scenarios"].append(case)
    elif change == "case":
        case["batches"][1]["examples"][0]["key"] = "case0"
    elif change == "shell":
        case["command"] = "unapproved"
    else:
        case["batches"][0]["examples"] = [
            dict(key=f"test{i}", request={}, expected={}) for i in range(512)
        ]
    with pytest.raises(ValueError):
        AcceptancePlan.model_validate_json(canonical(data))


def test_previous_requires_regular_files_in_current_lineage(repo):
    (repo / "__main__.py").write_text("print('{}')\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "release")
    old = commit(repo)
    (repo / "read.py").symlink_to("__main__.py")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "symlink")
    new = commit(repo)
    with pytest.raises(CairnError, match="REBASE_REQUIRED"):
        _previous(repo, new, old, ("__main__.py",))
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        _previous(repo, new, new, ("__main__.py", "read.py"))
    assert _previous(repo, old, new, ("__main__.py",))


def test_expiry_missing_and_wrongly_typed_responses_never_pass(monkeypatch):
    (scenario,) = AcceptancePlan.model_validate_json(canonical(plan("current"))).scenarios
    called = []

    def run(box, candidate, batches, *, previous, timeout):
        assert previous is None and 0 < timeout <= 30
        called.append(batches)
        assert batches == [("current", [{"read": True}])]
        return [] if len(called) == 1 else [{"value": True}]

    monkeypatch.setattr(acceptance, "run_artifact", run)
    args = (Path("/unused"), b"new", b"unused", scenario)
    assert _check(*args, 0)["status"] == "INCOMPLETE" and not called
    assert _check(*args, time.monotonic() + 60)["status"] == "INCOMPLETE"
    row = _check(*args, time.monotonic() + 60)
    assert row == dict(key="flow", status="FAILED", checked=1, failed=["case0"])


@pytest.mark.parametrize(
    "versions",
    [
        ("previous", "current"),
        ("current", "previous"),
        ("previous", "current", "previous", "current"),
    ],
)
def test_explicit_rollback_must_exercise_both_transitions(versions):
    data = plan(*versions)
    data["scenarios"][0]["rollback"] = True
    with pytest.raises(ValueError):
        AcceptancePlan.model_validate_json(canonical(data))
