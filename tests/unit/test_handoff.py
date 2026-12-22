"""A fresh baseline, a verified regression and a navigation hint are different things."""

import json
import os
import subprocess
import sys

import pytest
from pydantic import ValidationError

from cairn.binding import bind
from cairn.code import snapshot
from cairn.errors import CairnError
from cairn.git import git
from cairn.handoff import HandoffRequest, plan_handoff
from cairn.safety import digest, sha


@pytest.fixture
def checkout(repo, tmp_path):
    (repo / "src/billing").mkdir(parents=True)
    (repo / "src/billing/pay.py").write_text(
        "class Payment:\n    async def charge(self): pass\n\n"
        "def quote(): raise NotImplementedError\n"
    )
    (repo / "src/billing/other.py").write_text(
        "raise RuntimeError('never import')\n# charge\nother='charge'\n"
        "class Other:\n    def charge(self): pass\n"
    )
    (repo / "test_bill.py").write_text(
        "from billing.pay import Payment\n\ndef test_retry(): pass\n"
    )
    (repo / "out.py").write_text("def charge(): pass\n")
    git(repo, "add", "src/billing", "test_bill.py", "out.py")
    git(repo, "commit", "-qm", "initial")
    cfg = tmp_path / "config"
    b = bind(cfg, tmp_path / "memory", repo, "shop", "dev")
    target = dict(
        key="retry",
        test=dict(
            path="test_bill.py",
            runner="pytest",
            symbol="test_retry",
            content_sha256=sha((repo / "test_bill.py").read_bytes()),
        ),
        expected_cases=[digest("retry[A]"), digest("retry[B]")],
    )
    req = dict(
        scope=dict(
            project_id="shop",
            workspace_id="dev",
            code_fingerprint=snapshot(repo).fingerprint,
            runtime_fingerprint="1" * 64,
        ),
        task="Inspect Payment.charge and keep quote stable.",
        memory_revision=b.store.head(),
        roots=["src/billing"],
        targets=[target],
        minimum_keys=["retry"],
    )
    ok = dict(
        scope=req["scope"],
        test=target["test"],
        origin="session",
        evidence_sha256=digest("receipt"),
        exit_code=0,
        outcomes=[dict(case=q, status="passed") for q in target["expected_cases"]],
    )
    return b, cfg, req, ok


def advise(b, req, *rows):
    return plan_handoff(b, HandoffRequest.model_validate(dict(req, observations=rows)))


def test_inherited_success_never_discharges_the_delivery_minimum(checkout):
    b, _, req, ok = checkout
    p = advise(b, req, dict(ok, origin="handoff"))
    assert p.decisions[0].action == "COVERED"
    assert p.minimum[0].action == "RUN" and p.minimum[0].reason == "HANDOFF_ONLY"
    assert p.remaining == ("retry",)
    assert p.minimum[0].test.path == "test_bill.py"
    current = advise(b, req, ok)
    assert not current.remaining and current.minimum[0].action == "SATISFIED"
    assert current.minimum[0].evidence_sha256 == ok["evidence_sha256"]
    for change in [
        dict(outcomes=ok["outcomes"][:1]),
        dict(exit_code=1),
        dict(outcomes=[]),
        dict(scope=dict(ok["scope"], runtime_fingerprint="3" * 64)),
        dict(outcomes=[ok["outcomes"][1]] * 2),
    ]:
        pending = advise(b, req, ok, dict(ok, **change))
        assert pending.remaining == ("retry",)
        assert pending.minimum[0].evidence_sha256 is None


def test_no_reuse_after_new_files_test_drift_or_pinned_revision_change(checkout):
    b, _, req, ok = checkout
    (b.repo / "new_test.py").write_text("def test_extra(): pass\n")
    with pytest.raises(CairnError, match="REVISION_CONFLICT"):
        advise(b, req, ok)

    def updated():
        return dict(
            req, scope=dict(req["scope"], code_fingerprint=snapshot(b.repo).fingerprint)
        )

    assert advise(b, updated(), ok).minimum[0].reason == "INPUTS_CHANGED"
    (b.repo / "test_bill.py").write_text("# no longer the same")
    assert advise(b, updated(), ok).minimum[0].action == "REVIEW_SOURCE"
    with pytest.raises(CairnError, match="REVISION_CONFLICT"):
        advise(b, dict(updated(), memory_revision="1" * 40), ok)


@pytest.mark.parametrize("keys", [[], ["retry", "retry"], ["absent"]])
def test_minimum_has_to_be_explicit_and_unambiguous(checkout, keys):
    b, _, req, _ = checkout
    with pytest.raises(ValidationError):
        advise(b, dict(req, minimum_keys=keys))


def test_minimum_preserves_every_key_and_respects_stricter_duplicate(checkout):
    b, _, req, ok = checkout
    req["targets"].append(dict(req["targets"][0], key="duplicate", require_fresh=True))
    req["minimum_keys"].append("duplicate")
    p = advise(b, req, ok)
    assert p.remaining == ("retry", "duplicate") and len(p.decisions) == 1
    assert all(v.reason == "FRESH_REQUIRED" for v in p.minimum)


def test_locations_require_real_definitions_and_scope(checkout):
    b, cfg, req, _ = checkout
    p = advise(b, req)
    first = p.navigation.entries[0]
    assert (first.path, first.symbol, first.line) == ("src/billing/pay.py", "Payment.charge", 2)
    assert "TASK_SYMBOL" in first.reasons and "TEST_IMPORT" in first.reasons
    assert all(i.path.startswith("src/billing/") for i in p.navigation.entries)
    assert len(p.navigation.entries) <= 5
    assert p.navigation.incomplete is False
    assert not advise(
        b, dict(req, task="irrelevant", roots=["src/billing/other.py"])
    ).navigation.entries
    for root in ["../src", "/etc", ".git", "**"]:
        with pytest.raises(ValidationError):
            advise(b, dict(req, roots=[root]))
    cmd = [
        sys.executable,
        "-I",
        "-B",
        "-m",
        "cairn.cli",
        "--config",
        str(cfg),
        "plan-handoff",
        "-",
    ]
    run = subprocess.run(
        cmd,
        input=json.dumps(req).encode(),
        capture_output=True,
        env={"PATH": os.environ["PATH"], "HOME": str(cfg.parent)},
    )
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == p.model_dump(mode="json")
    assert b.store.head() == req["memory_revision"]


def test_bad_source_is_not_executed_or_guessed(checkout):
    b, _, req, _ = checkout
    path = b.repo / "src/billing/pay.py"
    path.write_text("def charge(:")
    req["scope"]["code_fingerprint"] = snapshot(b.repo).fingerprint
    nav = advise(b, req).navigation
    assert nav.incomplete and all(c.path != "src/billing/pay.py" for c in nav.entries)


def test_no_unverified_or_cross_workspace_lesson(checkout):
    b, _, req, _ = checkout
    with pytest.raises(CairnError, match="NOT_FOUND"):
        advise(b, dict(req, lessons=[dict(memory_id="missing", record_version="5" * 64)]))
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        advise(b, dict(req, scope=dict(req["scope"], workspace_id="another")))


def test_qualified_names_and_paths_never_match_arbitrary_suffixes(checkout):
    b, _, req, _ = checkout

    def marked(task, reason):
        return {
            (e.path, e.symbol)
            for e in advise(b, dict(req, task=task)).navigation.entries
            if reason in e.reasons
        }

    pay = "src/billing/pay.py"
    other = "src/billing/other.py"
    assert marked("Payment.charge", "TASK_SYMBOL") == {(pay, "Payment.charge")}
    assert marked("排查 billing.pay.Payment.charge()。", "TASK_SYMBOL") == {
        (pay, "Payment.charge")
    }
    assert not marked("Missing.charge", "TASK_SYMBOL")
    assert not marked("different.Payment.charge", "TASK_SYMBOL")
    assert marked("charge", "TASK_SYMBOL") == {(pay, "Payment.charge"), (other, "Other.charge")}
    assert not marked("src/billing/other.py.bak", "TASK_PATH")
    assert not marked("different/other.py", "TASK_PATH")
    assert marked("请查看 src/billing/other.py.", "TASK_PATH") == {(other, "Other")}


def test_partial_scans_and_untracked_symbols_stay_explicit(checkout, monkeypatch):
    from cairn import entrypoints

    b, _, req, _ = checkout
    monkeypatch.setattr(entrypoints, "_MAX_FILES", 1)
    first = advise(b, req).navigation
    assert first.incomplete and first.scanned == 1 and first.entries[0].path.endswith("/pay.py")
    monkeypatch.setattr(entrypoints, "_MAX_FILES", 128)
    root = b.repo / "src/billing"
    (root / "new.py").write_text("def new_operation(): pass\n")
    (root / "pay.py").write_text("#" * 262145)
    req["scope"]["code_fingerprint"] = snapshot(b.repo).fingerprint
    nav = advise(b, dict(req, task="new_operation")).navigation
    assert nav.incomplete and not nav.entries


def test_unlisted_observations_and_empty_inventories_never_fill_the_minimum(checkout):
    b, _, req, ok = checkout
    req["targets"][0]["expected_cases"] = []
    plan = advise(b, req, ok)
    assert plan.remaining == ("retry",)
    assert plan.minimum[0].reason == "UNKNOWN_INVENTORY"
    assert plan.minimum[0].expected_count == 0
