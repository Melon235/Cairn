"""Long editing boundary in a real local dsh process, with no model traffic."""

import pytest

from .dsh_case import BEFORE, READ, edit
from .dsh_flash_case import (
    assessment_flags,
    events,
    local_messages,
    run_flash,
    static_policy,
)
from .dsh_support import workspace
from .dsh_transport import settings


@pytest.mark.parametrize("edits", [64, 65])
def test_maximum_confirmed_changes(service, repo, tmp_path, edits):
    workspace(service, repo)
    pin = service.store.head()
    dsh, env = settings(tmp_path, tmp_path / "cfg")
    flags = assessment_flags(tmp_path, static_policy(), "assist") + ["--max-changes", "64"]
    current = BEFORE
    count = 0

    def choose(_):
        nonlocal count, current
        count += 1
        if count == 1:
            return [READ], ""
        if count <= edits + 1:
            previous, current = current, f"{BEFORE} + {count - 1}"
            return [edit(previous, current)], ""
        return [], "DONE"

    with local_messages(tmp_path, env, choose, limit=67):
        result = run_flash(tmp_path, repo, env, dsh, flags, b"Apply the billing changes.")
    trace = events(tmp_path)
    assert f"{BEFORE} + {edits}\n" in (repo / "pkg/billing.py").read_text()
    assert service.store.head() == pin
    assert count == 66, (count, result.stderr[-300:], trace[-4:])
    assert trace[-1]["attempts"] == 0
    failures = [r for r in trace if r["event"] == "refresh_failed"]
    if edits == 64:
        assert result.returncode == 0 and result.stdout.strip() == b"DONE"
        assert not failures and trace[-1]["disposition"] == "CHECKED"
        assert sum(r["event"] == "impact" for r in trace) == edits
    else:
        # The tool already wrote the file. This is a budget for re-verification,
        # not a promise to roll back edits made by the host.
        assert result.returncode and b"BUDGET_EXHAUSTED" in result.stderr
        (failure,) = failures
        assert failure["reason"] == "BUDGET_EXHAUSTED"
        assert failure["changes"] == failure["limit"] == 64
        assert trace[-1]["disposition"] == "UNCONFIRMED"
        assert not any(r["event"] == "sealed" for r in trace)
