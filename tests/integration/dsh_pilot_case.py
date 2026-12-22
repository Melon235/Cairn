"""The paired trial harness, using deterministic synthetic SSE and a fake credential only."""

import json
import os
import re
import tempfile
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from evaluation.development.flash.pilot.billing import measured
from evaluation.development.flash.pilot.host import FAKE, launch, prepare, seed
from evaluation.development.flash.pilot.score import facts, score
from evaluation.development.flash.pilot.tasks import check_manifest, tasks

from .dsh_transport import respond


def answer(task, arm, n, message):
    case = task.case
    if n == 1:
        return [("read", {"file_path": case.path})], ""
    if n == 2 and case.fix:
        return [
            ("edit", dict(file_path=case.path, old_string=case.expression, new_string=case.fix))
        ], ""
    last = json.dumps(message["messages"], ensure_ascii=False)
    if n == 2 + bool(case.fix) and not case.syntax:
        if arm == "A":
            return [("cairn_verify", dict(ref=re.findall(r"V1-[0-9a-f]{16}", last)[-1]))], ""
        return [("run_checks", {})], ""
    if case.syntax:
        cite = case.path + "#L1-L" + str(len(case.syntax.splitlines()))
    elif arm == "G":
        cite = re.findall(r"\[R:[a-f0-9]{16}\]", last)[-1]
    else:
        cite = "[C:" + re.findall(r"V1-[0-9a-f]{16}", last)[-1] + "@1]"
    return [], json.dumps(
        dict(entry=case.path, answer=case.expected, cite=cite if task.cites else "")
    )


@contextmanager
def script(task, arm):
    errors = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            try:
                assert self.headers["x-api-key"] == "synthetic-loopback-only"
                assert self.path == "/anthropic/v1/messages"
                payload = json.loads(self.rfile.read(int(self.headers["content-length"])))
                requests.append(payload)
                calls, text = answer(task, arm, len(requests), payload)
                respond(self, len(requests), calls, text)
            except Exception as exc:
                errors.append(exc)
                self.send_error(400)

    requests = []
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.03,), daemon=True)
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join()
    if errors:
        raise errors[0]


@pytest.mark.parametrize("task", tasks(), ids=lambda q: q.id)
def test_paired_script(task):
    check_manifest()
    dsh = Path(os.environ["CAIRN_DSH_TEST_BIN"])
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="synthetic-") as temp:
        root = Path(temp)
        case = task.case
        before = facts(root, case, case.source().encode())
        assert before["truth"] == ("BLOCKED" if case.fix else case.expected)
        if case.fix:
            assert before["published"]["failed"] > 0
        pin = seed(root, task)
        dummy = root / "synthetic.yaml"
        binding = f"version: 1\nrefs:\n  DEEPSEEK_API_KEY: {FAKE}\n"
        dummy.write_text(binding)
        dummy.chmod(0o600)
        for arm in task.order:
            prepared = prepare(root, task, arm, pin, dsh, credentials=dummy)
            with script(task, arm) as port:
                result = launch(*prepared, dsh, task, port=port)
            assert result["code"] == 0
            assert json.loads(result["answer"])["answer"] == task.case.expected
            assert result["source"].decode() == task.case.source(True)
            assert result["recalled"]
            assert dummy.read_text() == binding
            reference = facts(root, task.case, result["source"])
            record = score(task, result, reference)
            assert record["strict"], (record, result["events"])
            expected = "BLOCKED" if case.samples and case.expected == "NO" else "CHECKED"
            if arm == "A":
                assert result["evidence"][-1]["disposition"] == expected
            else:
                assert not result["evidence"]
            requests = [r for r in result["events"] if r["type"] == "request"]
            settled = [r for r in result["events"] if r["type"] == "settled"]
            assert len(requests) == len(settled) == 2 + bool(case.samples) + bool(case.fix)
            assert all(row["model"] == "deepseek-flash" for row in settled)
            assert len(measured(result["events"])) == len(settled)
            print(
                json.dumps(
                    dict(
                        script=task.id,
                        arm=arm,
                        sent=len(requests),
                        first_bytes=requests[0]["recall"],
                        entry=record["entry"],
                        citation=record["citation"],
                        before=before["truth"],
                        expected=expected,
                        reference=reference["truth"],
                    )
                ),
                flush=True,
            )
