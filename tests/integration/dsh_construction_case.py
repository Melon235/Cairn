"""Opt-in large synthetic host exercise. No model or real project."""

import json
import os
import re
import time

from conftest import vcs

from cairn.dsh_history import publish
from cairn.safety import sha
from evaluation.development.flash.construction.exercise import (
    PUBLIC,
    SCOPE,
    SELECTOR,
    STATES,
    end_to_end,
    tree,
    write,
)

from .dsh_flash_case import assessment_flags, events, local_messages, run_flash
from .dsh_transport import settings

ENTRY = "app/core/service.py"


def test_construction_controls(repo, tmp_path, service):
    base = tree("baseline")
    write(repo, base)
    vcs(repo, "add", "app", "tests", "__main__.py")
    vcs(repo, "commit", "-qm", "Synthetic dispatch pricing")
    start = time.monotonic()
    report = publish(service, "app", "tests", 1)
    index_ms = round(1000 * (time.monotonic() - start))
    assert report["created"] == 1029 and not report["parse_omissions"]
    print("INDEX", report["created"], len(report["receipts"]), index_ms, flush=True)
    pin = service.store.head()
    for state in STATES:
        files = tree(state)
        write(repo, files)
        home = tmp_path / state
        home.mkdir(mode=0o700)
        dsh, env = settings(home, tmp_path / "cfg")
        env["CAIRN_BWRAP"] = os.environ.get("CAIRN_BWRAP", "/usr/bin/bwrap")
        policy = dict(
            schema=1,
            policy_id="parcel",
            project_id="shop",
            workspace_id="dev",
            roots=SCOPE[:2],
            test_roots=SCOPE[2:],
            execution_mode="isolated",
            claim_templates=[
                dict(
                    key="entry",
                    predicate="defines_symbol",
                    subject="quote",
                    path=ENTRY,
                    requirement="must_hold",
                )
            ],
            probe_groups=[
                dict(
                    id="part",
                    adapter="pytest_minimum",
                    endpoint_id="pytest_v1",
                    minimum_keys=["quantity"],
                )
            ],
            final_answer=dict(entry_key="entry", scope="checks", citation="required"),
        )
        minimum = [
            dict(
                key="quantity",
                require_fresh=True,
                expected_cases=[sha(SELECTOR.encode())],
                test=dict(
                    path="tests/public/test_quote.py",
                    runner="pytest",
                    symbol="test_quantity",
                    content_sha256=sha(PUBLIC.encode()),
                ),
            )
        ]
        spec = home / "must.json"
        spec.write_text(json.dumps(minimum))
        flags = assessment_flags(home, policy, "assist") + ["--minimum", spec]
        calls = []
        want = "NO" if state == "baseline" else "YES"

        def answer(payload, calls=calls, want=want):
            calls.append(True)
            if len(calls) == 1:
                return [("read", dict(file_path=ENTRY))], ""
            if len(calls) == 2:
                text = json.dumps(payload["messages"])
                ref = re.findall("V1-[0-9a-f]{16} quantity", text)[-1].split()[0]
                return [("cairn_verify", dict(ref=ref))], ""
            return [], json.dumps(dict(entry=ENTRY, answer=want, cite=""))

        t = {}
        with local_messages(home, env, answer) as sent:
            output = run_flash(
                home, repo, env, dsh, flags, b"Does quote pass the quantity minimum?", clock=t
            )
        assert output.returncode == 0 and len(sent) == 3, output.stderr[-350:]
        data = json.loads(output.stdout)
        assert data["answer"] == want and re.fullmatch(r"\[C:V1-[0-9a-f]{16}@1\]", data["cite"])
        log = events(home)
        verdict = log[-1]["disposition"]
        assert verdict == ("BLOCKED" if state == "baseline" else "CHECKED")
        assert len([e for e in log if e["event"] == "delivered"]) == 1
        current = {p: (repo / p).read_bytes() for p in files}
        assert current == files
        full = end_to_end(current, home / "dispatch.pyz")
        assert full["correct"] == (4096 if state == "complete" else 1024)
        assert service.store.head() == pin
        print("BUILD", state, verdict, full["correct"], t["dsh_ms"], flush=True)
