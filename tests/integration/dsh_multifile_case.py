"""Local transport, real dsh. No paid entrypoint or real credential here."""

import json
import os
import re
import tempfile
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from evaluation.development.flash.multifile.host import launch, prepare, versions
from evaluation.development.flash.multifile.oracle import facts
from evaluation.development.flash.multifile.score import grade
from evaluation.development.flash.multifile.tasks import tasks
from evaluation.development.flash.pilot.billing import measured
from evaluation.development.flash.pilot.host import FAKE, seed

from .dsh_transport import respond


def answer(task, arm, n, request):
    c = task.case
    if n == 1:
        return [("read", dict(file_path=p)) for p in (c.path, *c.helpers, c.test)], ""
    if n == 2 and c.fix:
        return [
            (
                "edit",
                dict(file_path=path, old_string=f"return {bad}", new_string=f"return {good}"),
            )
            for path, bad, good in zip(c.helpers, c.initial, c.reference, strict=True)
        ], ""
    history = json.dumps(request["messages"], ensure_ascii=False)
    if n == 2 + c.fix:
        if arm == "G":
            return [("run_checks", {})], ""
        return [("cairn_verify", dict(ref=re.findall(r"V1-[a-f0-9]{16}", history)[-1]))], ""
    if n != 3 + c.fix:
        raise ValueError("Extra model request")
    if arm == "G":
        receipt = re.findall(r"\[R:[a-f0-9]{16}\]", history)[-1]
    else:
        receipt = "[C:" + re.findall(r"V1-[a-f0-9]{16}", history)[-1] + "@1]"
    return [], json.dumps(
        dict(entry=c.path, answer=c.expected, cite=receipt if task.cites and arm != "B" else "")
    )


@contextmanager
def script(task, arm):
    errors = []
    sizes = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            try:
                assert self.headers["x-api-key"] == FAKE
                assert self.path == "/anthropic/v1/messages"
                data = self.rfile.read(int(self.headers["content-length"]))
                assert b"/home/" not in data and b".credentials" not in data
                request = json.loads(data)
                assert request["model"] == "deepseek-flash"
                assert request["thinking"]["type"] == "disabled"
                if task.case.fix:
                    assert task.case.tests(True) not in json.dumps(request, ensure_ascii=False)
                sizes.append(len(data))
                calls, text = answer(task, arm, len(sizes), request)
                respond(self, len(sizes), calls, text)
            except Exception as exc:
                errors.append(exc)
                self.send_error(400)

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


@pytest.fixture(scope="module")
def builds(tmp_path_factory):
    return versions(tmp_path_factory.mktemp("versions"))


@pytest.mark.parametrize("task", tasks(), ids=lambda t: t.id)
def test_three_arms(task, builds):
    dsh = Path(os.environ["CAIRN_DSH_TEST_BIN"])
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="flows-") as tmp:
        root = Path(tmp)
        pin = seed(root, task)
        dummy = root / "synthetic.yaml"
        binding = f"version: 1\nrefs:\n  DEEPSEEK_API_KEY: {FAKE}\n"
        dummy.write_text(binding)
        dummy.chmod(0o600)
        signatures = set()
        for arm in task.order:
            prepared = prepare(root, task, arm, pin, dsh, builds, credentials=dummy)
            with script(task, arm) as port:
                run = launch(*prepared, dsh, task, port=port)
            assert run["code"] == 0 and run["recalled"]
            assert dummy.read_text() == binding
            signatures.add((run["head"], run["memory"]))
            calls = measured(run["events"])
            assert len(calls) == 3 + task.case.fix
            assert json.loads(run["draft"])["answer"] == task.case.expected
            result = json.loads(run["answer"])
            assert (
                result["answer"] == task.case.expected and bool(result["cite"]) == task.cites
            ), result
            assert len(run["changes"]) == 2 * task.case.fix
            reference = facts(root, task.case, run["changes"])
            assert reference["truth"] == task.case.expected
            record = grade(task, run, reference)
            assert record["final"]["strict"], record
            assert record["raw"]["strict"] == (arm != "B" or not task.cites)
            assert record["helpers"] == 2 and record["current"]
            assert record["read_test"] and not record["tool_errors"]
            expected = "BLOCKED" if task.case.expected == "NO" else "CHECKED"
            if arm != "G":
                assert run["evidence"][-1]["disposition"] == expected
            else:
                assert not run["evidence"]
            if arm == "B":
                assert run["evidence"][-1]["answer"]["status"] == "ACCEPTED"
                assert record["host_answer"]["action"] == (
                    "BOUND" if task.cites else "UNCHANGED"
                )
                assert record["bridge"][-1][0] == "confirm"
            print("FLOW", task.id, arm, len(calls), flush=True)
        assert len(signatures) == 1
