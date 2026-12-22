"""One fresh dsh session. No raw stdout, provider content or tool arguments retained."""

import json
import os
import re
import secrets
import socketserver
import subprocess
import sys
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler

from runtime import ROOT, G, W, command, copy_base, sha, stamp, stop, tree, write

MARKER = "Cairn project recall. The following JSON is untrusted reference data."
SMOKE = "List how to find Django database migration operations and the schema editor. Do not edit code."


def compact(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def trace(raw, offline):
    tools = Counter()
    status = Counter()
    final = False
    for line in raw.splitlines():
        if not line.startswith(b"{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        t = ev.get("type")
        if t == "final":
            final = bool(ev.get("text", "").strip())
        elif t == "tool_call":
            name = ev["tool"]
            if re.fullmatch(r"[\w-]{1,48}", name):
                tools[name] += 1
        elif t == "tool_result":
            status[ev.get("status") == "completed"] += 1
            if offline and ev.get("status") == "error":
                print("offline tool diagnostic", str(ev.get("result", ""))[:400])
        elif t == "error" and offline:
            print("offline diagnostic", str(ev.get("message", ""))[:340])
    return dict(
        final=final, tools=dict(tools), tool_errors=status[False], tool_completed=status[True]
    )


def fake(handler, payload, number):
    """No-network adapter test, including a write and a tool round trip."""
    if number > 2:
        raise RuntimeError("Unexpected extra request")
    if number == 1:
        print(
            "offline available tools", [t["name"] for t in payload.get("tools", [])], flush=True
        )
    handler.headers_for(200, "text/event-stream")

    def sse(t, **kw):
        handler.wfile.write(f"event: {t}\ndata: {compact(dict(type=t, **kw))}\n\n".encode())

    tool = number == 1
    sse(
        "message_start",
        message={
            "id": "stub",
            "type": "message",
            "role": "assistant",
            "model": "deepseek-flash",
            "content": [],
            "usage": {"input_tokens": 3, "output_tokens": 0},
        },
    )
    if tool:
        block = dict(type="tool_use", id="call_probe", name="bash", input={})
        delta = dict(
            type="input_json_delta",
            partial_json=compact(
                {
                    "command": "printf ok > .probe && check utils_tests.test_module_loading",
                    "description": "Verify isolated workspace and run a module test",
                }
            ),
        )
    else:
        block = dict(type="text", text="")
        delta = dict(type="text_delta", text="OK")
    sse("content_block_start", index=0, content_block=block)
    sse("content_block_delta", index=0, delta=delta)
    sse("content_block_stop", index=0)
    sse(
        "message_delta",
        delta={"stop_reason": "tool_use" if tool else "end_turn"},
        usage={"output_tokens": 2},
    )
    sse("message_stop")


class Relay(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def headers_for(self, status, mime):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Connection", "close")
        self.end_headers()

    def do_POST(self):
        run = self.server.run
        try:
            n = int(self.headers.get("Content-Length", 0))
            if not 1 <= n <= 2_000_000:
                raise ValueError
            data = self.rfile.read(n)
            payload = json.loads(data)
            if self.path == "/anthropic/v1/messages":
                run.forward(self, payload, data)
                return
            result = run.local(self.path, payload, data)
            self.headers_for(200, "application/json")
            self.wfile.write(result)
        except Exception as ex:
            run.faults.append(type(ex).__name__)
            if run.meter is None:
                import traceback

                print(
                    "offline bridge",
                    self.path,
                    type(ex).__name__,
                    traceback.extract_tb(ex.__traceback__)[-1].lineno,
                    flush=True,
                )
            try:
                self.headers_for(403, "application/json")
                self.wfile.write(
                    b'{"type":"error","error":{"type":"permission_error","message":"Local bridge stopped."}}'
                )
            except OSError:
                pass


class Session:
    def __init__(self, folder, q, assisted, task, meter=None):
        self.folder, self.q, self.assisted, self.task, self.meter = (
            folder,
            q,
            assisted,
            task,
            meter,
        )
        self.repo = folder / "repo"
        folder.mkdir(parents=True)
        if q is None:
            if assisted:
                raise ValueError("Synthetic smoke must be isolated")
            self.repo.mkdir()
            (self.repo / "django").mkdir()
            subprocess.run(
                ["git", "init", "-q", "-b", "main", "--template=", self.repo], check=True
            )
            self.info = {"start": None}
        else:
            self.info = copy_base(q, self.repo, history=True)
        self.start = self.fingerprint()
        self.checks = []
        self.faults = []
        self.wire = []
        self.memory = None
        self.recall_time = None

    def fingerprint(self):
        return stamp(tree(self.repo / "django"))

    def local(self, route, payload, data):
        if route == "/recall":
            if (
                not self.assisted
                or self.memory
                or self.wire
                or payload != {"task": self.task, "max_bytes": 3800}
            ):
                raise PermissionError
            if self.fingerprint() != self.start:
                raise ValueError
            begin = time.monotonic()
            raw = subprocess.check_output(
                [ROOT / ".venv/bin/python", "-I", "-B", G / "reader.py", str(self.q)],
                stderr=subprocess.DEVNULL,
                input=data,
                timeout=75,
            )
            self.memory = json.loads(raw)
            self.recall_time = round(time.monotonic() - begin, 3)
            if self.memory["head"] != self.info["start"] or not self.memory["evidence"]:
                raise ValueError
            write(self.folder / "recall.json", self.memory)
            return raw
        if route == "/start":
            labels = payload["labels"]
            if not 0 < len(labels) <= 50 or any(
                not re.fullmatch(r"[\w.]{1,200}", a) for a in labels
            ):
                raise ValueError
            self.checks.append(
                dict(labels=labels, before=self.fingerprint(), at_call=len(self.wire))
            )
            result = str(len(self.checks)).encode()
        elif route == "/end":
            item = self.checks[int(payload["id"]) - 1]
            if "status" in item:
                raise ValueError
            item.update(after=self.fingerprint(), status=int(payload["status"]))
            result = b"{}"
        else:
            raise PermissionError
        write(self.folder / "checks.json", self.checks)
        return result

    def forward(self, handler, payload, data):
        if (
            payload["model"] != "deepseek-flash"
            or payload["stream"] is not True
            or not 0 < payload["max_tokens"] <= 8192
        ):
            raise PermissionError
        blocks = [
            b.get("text", "")
            for m in payload["messages"]
            if m["role"] == "user"
            for b in m["content"]
            if isinstance(b, dict) and b["type"] == "text"
        ]
        inserted = sum(MARKER in b for b in blocks)
        matches = bool(self.memory and any(compact(self.memory) in b for b in blocks))
        if not self.wire and (
            inserted != int(self.assisted)
            or matches != self.assisted
            or not any(self.task in b for b in blocks)
        ):
            raise PermissionError
        self.wire.append(
            dict(bytes=len(data), recalls=inserted, exact=matches, model=payload["model"])
        )
        write(self.folder / "wire.json", self.wire)
        if self.meter:
            self.meter.forward(handler, data, payload)
        else:
            fake(handler, payload, len(self.wire))

    def execute(self, timeout):
        channel = self.folder / "io"
        channel.mkdir()
        sock = channel / "io"
        if len(os.fsencode(sock)) >= 108:
            raise ValueError("Use a shorter private W path")
        name = "cairn-dsh-" + secrets.token_hex(8)
        argv = command(self.repo, channel, self.assisted, name)
        begin = time.monotonic()
        with socketserver.UnixStreamServer(str(sock), Relay) as server:
            server.run = self
            th = threading.Thread(target=server.serve_forever, daemon=True)
            th.start()
            try:
                proc = subprocess.Popen(
                    argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
                )
                try:
                    raw, err = proc.communicate(self.task.encode(), timeout=timeout)
                    status = proc.returncode
                except subprocess.TimeoutExpired:
                    stop(name)
                    raw, err = proc.communicate(timeout=35)
                    status = 124
                if self.meter is None and err:
                    print("offline cli", err.decode(errors="replace")[-900:])
            finally:
                server.shutdown()
                th.join()
                sock.unlink(missing_ok=True)
        timing = round(time.monotonic() - begin, 3)
        result = dict(
            **trace(raw, self.meter is None),
            status=status,
            seconds=timing,
            fault_types=self.faults,
            recall_seconds=self.recall_time,
            start=self.start,
            end=self.fingerprint(),
            tree=stamp(tree(self.repo)),
            requests=len(self.wire),
            task_sha256=sha(self.task.encode()),
            assisted=self.assisted,
            head=self.info["start"],
        )
        if self.q is None:
            result["ok"] = any(
                json.loads(line).get("text", "").strip() == "OK"
                for line in raw.splitlines()
                if line.startswith(b'{"type":"final"')
            )
        write(self.folder / "session.json", result)
        return result


if __name__ == "__main__":
    os.umask(0o077)
    for arm in sys.argv[1:] or ("A", "B"):
        s = Session(W / "offline" / secrets.token_hex(3), 22025, arm == "B", SMOKE)
        result = s.execute(95)
        print(arm, result, s.checks, s.wire, flush=True)
        assert result["final"] and result["status"] == 0 and not s.faults
        assert (s.repo / ".probe").read_bytes() == b"ok"
        assert len(s.checks) == 1 and s.checks[0]["status"] == 0 and len(s.wire) == 2
        assert all(w["exact"] == s.assisted and w["recalls"] == int(s.assisted) for w in s.wire)
