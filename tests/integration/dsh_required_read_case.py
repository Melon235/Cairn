"""Exercise the post-study policy in a real dsh without changing the frozen trial."""

import json
import os
import re

import pytest
from conftest import vcs

from evaluation.development.flash.multifile.tasks import tasks

from .dsh_flash_case import assessment_flags, events, local_messages, run_flash
from .dsh_transport import settings


@pytest.mark.parametrize(
    "identifier,mode,missing",
    [
        *((q.id, "full", []) for q in tasks()),
        ("M29", "skip", [2]),
        ("M29", "partial", [2]),
        ("M08", "skip", [2]),
        ("M02", "before_edit", [1, 2, 3]),
    ],
)
def test_current_sources(identifier, mode, missing, repo, service, tmp_path):
    task = next(q for q in tasks() if q.id == identifier)
    case = task.case
    for filename, data in task.files().items():
        file = repo / filename
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(data)
    vcs(repo, "add", "app", "tests")
    vcs(repo, "commit", "-qm", "Synthetic multi-file source")
    pin = service.store.head()
    # Only this new test policy adds the two required definitions.
    policy = task.policy("B")
    policy["project_id"] = "shop"
    # Policy identifiers are independent of Python names. One fixture has
    # a function named minimum_lot, but minimum_* keys belong to the planner.
    keys = ("prepare", "finish")
    policy["final_answer"]["read_keys"] = keys
    for key, path, name in zip(keys, case.helpers, case.stages, strict=True):
        policy["claim_templates"].append(
            dict(
                predicate="defines_symbol",
                key=key,
                subject=name,
                path=path,
                requirement="must_hold",
            )
        )
    minimum = tmp_path / "minimum.json"
    minimum.write_text(json.dumps(task.minimum()))
    flags = assessment_flags(tmp_path, policy, "assist") + ["--minimum", minimum]
    dsh, env = settings(tmp_path, tmp_path / "cfg")
    env["CAIRN_BWRAP"] = os.environ.get("CAIRN_BWRAP", "/usr/bin/bwrap")
    reads = [("read", dict(file_path=p)) for p in (case.path, *case.helpers)]
    if mode == "skip":
        reads.pop(1)
    if mode == "partial":
        reads[1][1]["limit"] = 1
    steps = [reads]
    if case.fix:
        steps.append(
            [
                ("edit", dict(file_path=p, old_string=f"return {a}", new_string=f"return {b}"))
                for p, a, b in zip(case.helpers, case.initial, case.reference, strict=True)
            ]
        )
    expected = len(steps) + 2
    ref = None

    def answer(payload):
        nonlocal ref
        if steps:
            return steps.pop(0), ""
        if not ref:
            history = json.dumps(payload["messages"])
            ref = re.findall(r"V1-[0-9a-f]{16}", history)[-1]
            # Once edits finish, renewed reads and the approved verification
            # may share one tool batch. No additional model round is required.
            renew = reads if case.fix and mode == "full" else []
            return [*renew, ("cairn_verify", dict(ref=ref))], ""
        return [], json.dumps(dict(entry=case.path, answer=case.expected, cite=""))

    with local_messages(tmp_path, env, answer) as sent:
        out = run_flash(tmp_path, repo, env, dsh, flags, task.prompt().encode())
    assert out.returncode == 0 and len(sent) == expected, out.stderr[-500:]
    assert "Read all 3 files fully." in json.dumps(sent[0]["messages"])
    entry_hint = json.dumps(f'Final entry="{case.path}".')[1:-1]
    assert entry_hint in json.dumps(sent[0]["messages"])
    if case.fix:
        assert "Reread all 3 files fully." in json.dumps(sent[2]["messages"])
        assert "Proof due" in json.dumps(sent[2]["messages"])
        assert json.dumps(sent[2]["messages"]).count(entry_hint) == 2
    assert service.store.head() == pin
    trace = events(tmp_path)
    (review,) = [e for e in trace if e["event"] == "answer"]
    assert trace[-1]["attempts"] == 1
    want = "BLOCKED" if case.expected == "NO" else "CHECKED"
    if missing:
        assert review["missing_reads"] == missing
        assert json.loads(out.stdout) == dict(cairn="REJECTED", reason="REQUIRED_READ")
        # A verified counterexample stays blocking even when the answer is rejected.
        if want != "BLOCKED":
            want = "UNCONFIRMED"
    else:
        assert review["status"] == "ACCEPTED"
        assert review["action"] == ("BOUND" if task.cites else "UNCHANGED")
        assert json.loads(out.stdout) == dict(
            entry=case.path, answer=case.expected, cite=f"[C:{ref}@1]" if task.cites else ""
        )
    assert trace[-1]["disposition"] == want
