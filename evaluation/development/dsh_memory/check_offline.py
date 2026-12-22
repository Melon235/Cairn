"""Small deterministic gates without Docker, Django data, credentials or HTTP."""

import io
import json
import os
import sys
import tempfile
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from common import HERE, POLICY, QUESTIONS, derived, original, task
from measurement import self_test
from session import Wire
from verify_metrics import check_behavior, check_rework, check_usage


def unreachable(*args, **kwargs):
    raise AssertionError("The offline validation cannot access credentials or network")


def check_meter():
    namespace = {"__name__": "offline_meter"}
    exec(compile(derived()["meter.py"], "meter.py", "exec"), namespace)
    payload = dict(model="deepseek-flash", stream=True, max_tokens=POLICY["max_tokens"])
    request = SimpleNamespace(headers={}, wfile=io.BytesIO())
    with tempfile.TemporaryDirectory() as d:
        ns = Path(d)
        namespace.update(W=ns, credential=unreachable, connection=unreachable)
        for status, bad, entries in (
            ("ROUTE", dict(model="other"), []),
            ("ROUTE", dict(stream=False), []),
            ("ROUTE", dict(tools=[{"type": "web_search"}]), []),
            ("CALL_CAP", {}, [dict(accounted=1, slot="s")] * 160),
            ("CALL_CAP", {}, [dict(accounted=1, slot="other")] * 640),
            ("COST_CAP", {}, [dict(accounted=POLICY["nano_usd"] - 1, slot="other")]),
        ):
            namespace["write"](ns / "meter.json", entries)
            meter = namespace["Meter"]("s", POLICY)
            try:
                meter.forward(request, b"small", payload | bad)
            except PermissionError:
                assert meter.block == status
            else:
                raise AssertionError(status)
            assert namespace["read"](ns / "meter.json") == entries


def check_stream():
    """Drive the full reservation and settlement path using only local in-memory stubs."""
    namespace = {"__name__": "offline_meter"}
    exec(compile(derived()["meter.py"], "meter.py", "exec"), namespace)

    class Clock:
        @staticmethod
        def now(tz):
            return datetime(2026, 12, 19, 1, 0, tzinfo=tz)

    class Stub:
        status = 200
        sock = SimpleNamespace(settimeout=lambda t: None)

        def getresponse(self):
            return nullcontext(self)

        def connect(self):
            pass

        def close(self):
            pass

        def getheader(self, *a):
            return "text/event-stream"

        def request(self, method, route, body, headers):
            assert (method, route, body) == ("POST", "/anthropic/v1/messages", b"x")
            assert headers["x-api-key"] == "synthetic" and "cookie" not in headers

        def __iter__(self):
            start = dict(
                message={
                    "model": "deepseek-flash",
                    "usage": {"input_tokens": 15, "cache_read_input_tokens": 35},
                },
                type="message_start",
            )
            end = dict(
                delta={"stop_reason": "end_turn"},
                usage={"output_tokens": 9},
                type="message_delta",
            )
            for item in [
                start,
                end,
                end,
                *([dict(type="message_stop")] if self.complete else []),
            ]:
                yield b"data: " + json.dumps(item).encode() + b"\n"

    payload = dict(
        model="deepseek-flash", stream=True, max_tokens=131072, thinking=dict(type="enabled")
    )

    def reply(status, mime):
        assert status == 200 and mime == "text/event-stream"

    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        namespace.update(
            W=root,
            credential=lambda: "synthetic",
            connection=Stub,
            datetime=SimpleNamespace(datetime=Clock, UTC=UTC),
        )
        for complete in [True, False]:
            Stub.complete = complete
            meter = namespace["Meter"]("s", POLICY)
            try:
                meter.forward(
                    SimpleNamespace(
                        headers={"cookie": "not forwarded"},
                        wfile=io.BytesIO(),
                        headers_for=reply,
                    ),
                    b"x",
                    payload,
                )
            except PermissionError:
                assert not complete and meter.block == "INCOMPLETE"
            row = namespace["read"](root / "meter.json")[-1]
            assert row["completed"] == complete and row["thinking"]
            assert row["accounted"] == (
                300 * 15 + 6 * 35 + 1200 * 9 if complete else row["reserved"]
            )
            assert not any(k in repr(row) for k in ("synthetic", "cookie", "api-key"))


def check_inputs():
    previous = original()
    for q in QUESTIONS:
        text = task(q)
        assert text.startswith(previous["tasks"][q]["task"]) and all(
            n not in text for n in QUESTIONS
        )
    files = derived()
    assert files["container.py"].count(b"131072") == 2
    assert (
        b'"--details"' in files["container.py"] and b'"--check-labels"' in files["container.py"]
    )
    assert b'max_tokens"] != 131072' in files["host.py"]
    assert (
        b"api.deepseek.com" in files["meter.py"]
        and b"/anthropic/v1/messages" in files["meter.py"]
    )
    assert not any(
        b".credentials.yaml" in files[name] for name in ("host.py", "container.py", "events.py")
    )
    assert not any(b"RERANK_ENV" in v for v in files.values())


def check_selection():
    from verify_pair import test_use

    dotted = "app.tests.History.test_case"
    hint = dict(
        path="tests/app/tests.py",
        runner="unittest",
        symbol="History.test_case",
        check_label=dotted,
    )
    labels = ["app", "other"]
    rows = [
        dict(at_call=1, labels=labels, events={dotted: "pass"}),
        dict(at_call=2, labels=["app.tests"], events={}),
        dict(at_call=3, labels=[dotted]),
        dict(at_call=4, labels=[dotted], events={dotted: "fail:AssertionError"}),
    ]
    [result] = test_use(dict(tests=[hint]), rows, labels)
    assert result["dotted_hint"]
    assert result["events"] == [
        dict(request=1, explicit=False, baseline=True, outcome="pass"),
        dict(request=3, explicit=True, baseline=False, outcome=None),
        dict(request=4, explicit=True, baseline=False, outcome="fail:AssertionError"),
    ]


def check_exposure():
    info = {"evidence": [{"sources": ["pkg/alpha.py"]}, {"sources": ["pkg/beta.py"]}]}
    trace = Wire(info)
    frame = [
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "one",
                    "name": "read",
                    "input": {"file_path": "pkg/alpha.py"},
                },
                {
                    "type": "tool_use",
                    "id": "two",
                    "name": "edit",
                    "input": {"file_path": "/work/pkg/beta.py"},
                },
                {
                    "type": "tool_use",
                    "id": "three",
                    "name": "read",
                    "input": {"file_path": "../pkg/alpha.py"},
                },
            ],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "one", "content": "sample"},
                {
                    "type": "tool_result",
                    "tool_use_id": "two",
                    "content": [{"type": "text", "text": "中文"}],
                },
                {
                    "type": "tool_result",
                    "tool_use_id": "three",
                    "content": "blocked",
                    "is_error": True,
                },
            ],
        },
    ]
    trace.add({"messages": []})
    trace.add({"messages": frame})
    trace.add({"messages": frame})
    events = trace.summary()["displays"]
    assert [e["refs"] for e in events] == [["E1"], ["E2"], []]
    assert events[2]["error"] and events[0]["issued_after"] == 1
    assert [e["bytes"] for e in events] == [12, 12, 14]
    assert all(
        s not in repr(trace.summary())
        for s in ("alpha", "beta.py", "中文", "sample", "blocked")
    )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 1:
        sys.exit("Requires assertions, no flags")
    os.umask(0o077)
    assert HERE.name == "dsh_memory"
    for fn in (
        check_behavior,
        check_rework,
        check_usage,
        check_inputs,
        check_meter,
        check_stream,
        check_selection,
        check_exposure,
        self_test,
    ):
        fn()
        print(fn.__name__, "OK")
