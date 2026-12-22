"""Exercise the installed plugin, actual headless stdout and signed, isolated checks."""

import json
import os
import re

import pytest
from conftest import vcs

from cairn.safety import sha

from .dsh_flash_case import assessment_flags, events, local_messages, run_flash, static_policy
from .dsh_transport import settings

ENTRY = "pkg/billing.py"
RETURN = "min(amount, limit)"


@pytest.mark.parametrize(
    "case,reason",
    [
        ("definition", "BOUND"),
        ("negative", "BOUND"),
        ("partial", "NOT_DELIVERED"),
        ("wrong", "CONCLUSION"),
        ("bad_json", "FORMAT"),
        ("check", "BOUND"),
        ("missing", "NO_CURRENT_PROOF"),
        ("counterexample", "BOUND"),
        ("repair", "BOUND"),
        ("unmodified", "NO_CURRENT_PROOF"),
        ("cleared", "CLEARED"),
        ("forged", "CITATION"),
        ("after_edit", "NO_CURRENT_PROOF"),
        ("prose", "CITATION"),
    ],
)
def test_answer_boundary(case, reason, repo, service, tmp_path):
    exercise(case, reason, repo, service, tmp_path)


def exercise(case, reason, repo, service, tmp_path, *, runtime=None, clock=None):
    dynamic = case not in {"definition", "negative", "partial", "wrong", "bad_json", "prose"}
    repair = case in {"repair", "unmodified", "cleared"}
    broken = case in {"counterexample", "repair", "cleared"}
    path = repo / ENTRY
    path.parent.mkdir()
    (path.parent / "__init__.py").write_text("")
    expression = "amount" if broken else RETURN
    path.write_text(f"def refund(amount, limit):\n    return {expression}\n")
    test = repo / "tests/test_refund.py"
    test.parent.mkdir()
    test.write_text(
        "from pkg.billing import refund\n\ndef test_limit():\n    assert refund(7, 2) == 2\n"
    )
    vcs(repo, "add", "pkg", "tests")
    vcs(repo, "commit", "-qm", "Add the published test")
    policy = static_policy()
    if case == "negative":
        policy["claim_templates"][0]["subject"] = "missing"
    if case != "prose":
        policy["final_answer"] = dict(
            entry_key="definition",
            scope="repair" if repair else "checks" if dynamic else "definition",
            citation="empty" if case == "cleared" else "required",
        )
    if dynamic:
        policy.update(
            execution_mode="isolated",
            probe_groups=[
                dict(
                    id="run",
                    adapter="pytest_minimum",
                    endpoint_id="pytest_v1",
                    minimum_keys=["refund"],
                )
            ],
        )
    flags = assessment_flags(tmp_path, policy, "assist")
    if dynamic:
        minimum = tmp_path / "minimum.json"
        minimum.write_text(
            json.dumps(
                [
                    dict(
                        key="refund",
                        test=dict(
                            path="tests/test_refund.py",
                            runner="pytest",
                            symbol="test_limit",
                            content_sha256=sha(test.read_bytes()),
                        ),
                        require_fresh=True,
                        expected_cases=[sha(b"tests/test_refund.py::test_limit")],
                    )
                ]
            )
        )
        flags.extend(["--minimum", minimum])
    proof = tmp_path / "proof"
    proof.mkdir(mode=0o700)
    flags.extend(["--evidence-dir", proof])
    dsh, env = settings(tmp_path, tmp_path / "cfg")
    env["CAIRN_BWRAP"] = os.environ.get("CAIRN_BWRAP", "/usr/bin/bwrap")
    ref = None
    calls = ["read"]
    if broken and repair:
        calls.append("edit")
    if dynamic and case != "missing":
        calls.append("cairn_verify")
    if case == "after_edit":
        calls.append("edit")
    expected = len(calls) + 1
    conclusion = (
        "FIXED"
        if repair
        else "NO"
        if case in {"wrong", "counterexample", "negative"}
        else "YES"
    )
    bogus = "[C:V1-aaaaaaaaaaaaaaaa@1]"

    def choose(msg):
        nonlocal ref
        payload = json.dumps(msg["messages"], ensure_ascii=False)
        if calls:
            name = calls.pop(0)
            if name == "read":
                keys = {"file_path": ENTRY}
                if case == "partial":
                    keys["limit"] = 1
            elif name == "edit":
                old = "return " + expression
                new = "return " + (RETURN if broken else "amount")
                keys = {"file_path": ENTRY, "old_string": old, "new_string": new}
            else:
                ref = re.findall(r"V[1-8]-[a-f0-9]{16} refund", payload)[-1].split()[0]
                keys = {"ref": ref}
            return [(name, keys)], ""
        if case == "prose":
            return [], "This needs review. " + bogus
        if case == "bad_json":
            return [], '{"entry":"pkg/billing.py","answer":"NO","answer":"YES","cite":""}'
        return [], json.dumps(
            dict(
                entry=ENTRY,
                answer=conclusion,
                cite=bogus if case in {"forged", "cleared"} else "",
            )
        )

    pin = service.store.head()
    times = []
    with local_messages(tmp_path, env, choose, timings=times) as received:
        out = run_flash(
            tmp_path,
            repo,
            env,
            dsh,
            flags,
            b"Inspect the entry and return the requested answer.",
            runtime=runtime,
            clock=clock,
        )
    assert out.returncode == 0, out.stderr[-800:]
    assert len(received) == expected and service.store.head() == pin
    trace = events(tmp_path)
    assert trace[0]["event"] == "planned"
    (review,) = proof.glob("review-*.jsonl")
    terminal = json.loads(review.read_text().splitlines()[-1])
    assert terminal["disposition"] == trace[-1]["disposition"]
    assert bogus not in review.read_text() and bogus not in json.dumps(trace)
    if reason in ("BOUND", "CLEARED"):
        assert terminal["answer"] == {"status": "ACCEPTED", "action": reason}, terminal
        assert terminal["disposition"] == ("BLOCKED" if case == "counterexample" else "CHECKED")
        cite = f"[C:{ref}@1]" if dynamic else ENTRY + "#L1-L2"
        if reason == "CLEARED":
            cite = ""
        assert json.loads(out.stdout) == dict(entry=ENTRY, answer=conclusion, cite=cite)
    else:
        assert terminal["disposition"] == "UNCONFIRMED"
        assert terminal["answer"] == {"status": "REJECTED", "reason": reason}
        if case != "prose":
            assert json.loads(out.stdout) == dict(cairn="REJECTED", reason=reason)
    assert trace[-1]["attempts"] == int(dynamic and case != "missing")
    if clock is not None:
        sequence = [item for item in trace if item["event"] == "bridge"]
        if sequence:
            assert [item["reuse"] for item in sequence] == [
                False,
                *([True] * (len(sequence) - 2)),
                False,
            ]
        clock.update(
            requests=len(received),
            first_ms=round(times[0]),
            between_ms=round(times[-1] - times[0]),
            tail_ms=clock["dsh_ms"] - round(times[-1]),
            ipc=[
                [item["op"], item["elapsed_ms"]] for item in trace if item["event"] == "bridge"
            ],
        )
