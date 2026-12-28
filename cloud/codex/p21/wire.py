"""Gate every actual dsh loopback POST on a private pre-send reservation.

The fetch hook is only a test instrument. The enclosing network namespace is
mandatory and has no path to the provider. We never store a prompt or a header.
"""

import io
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer

from cloud.codex.p15 import gate
from cloud.codex.p15b.common import receive, send
from tests.integration.dsh_transport import PRELOAD, respond

from .core import HASH, decode, exact, need, sha

END = "/anthropic/v1/messages"
ORIGINAL = 'return request("http://127.0.0.1:PORT/anthropic/v1/messages",options);'
RESERVE = """
  return (async () => {
    const body = Buffer.from(options.body);
    const grant = await request("http://127.0.0.1:PORT/intent", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body,
      redirect: "error",
    });
    if (grant.status !== 200) throw new Error("No local reservation");
    const token = await grant.text();
    if (!/^[0-9a-f]{64}$/.test(token)) throw new Error("Local reservation mismatch");
    headers.set("x-local-token",token);
    return request("http://127.0.0.1:PORT/anthropic/v1/messages",
                   {...options,body,headers,redirect:"error"});
  })();
"""


def rpc(op, **fields):
    send({"op": op, **fields})
    data = receive()
    exact(sorted(data), ["op", "reply"])
    exact(data["op"], op)
    return data["reply"]


def setup(port):
    exact(PRELOAD.count(ORIGINAL), 1)
    return PRELOAD.replace(ORIGINAL, RESERVE).replace("PORT", str(port))


class Reply:
    def __init__(self):
        self.wfile = io.BytesIO()
        self.headers = []

    def send_response(self, code):
        exact(code, 200)

    def send_header(self, name, value):
        self.headers.append([name, value])

    def end_headers(self):
        exact(self.headers, [["Content-Type", "text/event-stream"]])


def response(ordinal, calls, answer):
    reply = Reply()
    respond(reply, ordinal, calls, answer)
    body = reply.wfile.getvalue()
    need(0 < len(body) <= 4194304)
    receipt = gate.review("response", body)
    exact(
        receipt,
        dict(
            model="deepseek-flash",
            why="tool_use" if calls else "end_turn",
            usage=dict(input_tokens=100 + ordinal, output_tokens=5),
        ),
    )
    values = receipt["usage"]
    return body, [values["input_tokens"], 0, values["output_tokens"]]


@contextmanager
def messages(home, env, choose, spec):
    results = []
    errors = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            try:
                need(not errors, "PREVIOUS_FAILURE")
                need(self.headers.get_all("Transfer-Encoding") is None)
                (count,) = self.headers.get_all("Content-Length")
                size = int(count)
                need(0 < size <= 131072)
                request = self.rfile.read(size)
                exact(len(request), size)
                if self.path == "/intent":
                    body = decode(request)
                    exact(body["thinking"], {"type": "disabled"})
                    exact([body["max_tokens"], body["stream"]], [2048, True])
                    exact(sorted(t["name"] for t in body["tools"]), sorted(spec["tools"]))
                    report = gate.check_body(request, spec, len(results) + 1)
                    exact(report["body_sha256"], sha(request))
                    token = rpc("reserve", body=sha(request), size=size)
                    need(HASH.fullmatch(token))
                    self.send_response(200)
                    self.send_header("Content-Length", "64")
                    self.end_headers()
                    self.wfile.write(token.encode())
                    return
                exact(self.path, END)
                (token,) = self.headers.get_all("x-local-token")
                ordinal = len(results) + 1
                exact(
                    rpc("arrived", body=sha(request), size=size, token=token, n=ordinal),
                    ordinal,
                )
                message = decode(request)
                need(message["model"] == "deepseek-flash" and ordinal <= 24)
                need(not {"dsh_session_log", "dsh_plugin_packages"} & message.keys())
                results.append(message)
                calls, answer = choose(message)
                need(len(calls) <= 1 and bool(calls) != bool(answer))
                body, metered = response(ordinal, calls, answer)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()
                operation = calls[0][0] if calls else "end"
                exact(
                    rpc(
                        "settle",
                        token=token,
                        n=ordinal,
                        tool=operation,
                        usage=metered,
                    ),
                    ordinal,
                )
            except Exception as exc:
                errors.append(exc)
                self.send_error(400)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        path = home / "transport.mjs"
        path.write_text(setup(server.server_port))
        env.update(NODE_OPTIONS=f"--import={path.as_uri()}", PRESSURE="0")
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield results
        finally:
            server.shutdown()
            thread.join(timeout=30)
            need(not thread.is_alive())
        if errors:
            raise errors[0]
