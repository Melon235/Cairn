"""Real dsh frontend with only a local, deterministic Messages transport for engineering gates."""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

MARKER = "Cairn project recall."
PLUGIN = Path(__file__).resolve().parents[2] / "integrations/dsh"


def blocks(content):
    if isinstance(content, str):
        return content
    return "\n".join(b["text"] for b in content if b.get("type") == "text")


def respond(handler, n, calls, answer="DONE [C:E1]"):
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.end_headers()

    def send(event, **extra):
        data = json.dumps({"type": event, **extra})
        handler.wfile.write(f"event: {event}\ndata: {data}\n\n".encode())

    send(
        "message_start",
        message=dict(
            id=f"msg_{n}",
            type="message",
            role="assistant",
            model="deepseek-flash",
            content=[],
            usage={"input_tokens": 100 + n, "output_tokens": 0},
        ),
    )
    if not calls:
        send("content_block_start", index=0, content_block={"type": "text", "text": ""})
        send("content_block_delta", index=0, delta=dict(type="text_delta", text=answer))
        send("content_block_stop", index=0)
    for i, (name, args) in enumerate(calls):
        send(
            "content_block_start",
            index=i,
            content_block=dict(type="tool_use", id=f"tool_{n}_{i}", name=name, input={}),
        )
        send(
            "content_block_delta",
            index=i,
            delta=dict(type="input_json_delta", partial_json=json.dumps(args)),
        )
        send("content_block_stop", index=i)
    send(
        "message_delta",
        delta=dict(stop_reason="tool_use" if calls else "end_turn", stop_sequence=None),
        usage={"output_tokens": 5},
    )
    send("message_stop")


def settings(home, config):
    dsh = Path(os.environ["CAIRN_DSH_TEST_BIN"])
    assert dsh.is_absolute() and dsh.is_file()
    root = dsh.resolve().parents[1]
    package = json.loads((root / "package.json").read_bytes())
    assert (package["name"], package["version"]) == ("@deepseek-ai/dsh", "0.2.2-rc.1")
    env = dict(
        HOME=str(home),
        TMPDIR=str(home),
        DSH_HOME=str(home / "runtime"),
        PATH=f"{Path(sys.executable).parent}:/usr/local/bin:/usr/bin:/bin",
        LANG="C.UTF-8",
        CAIRN_CONFIG=str(config),
        CAIRN_DSN=os.environ["CAIRN_DSN"],
        OTEL_SDK_DISABLED="true",
        DO_NOT_TRACK="1",
        PYTHONDONTWRITEBYTECODE="1",
        DEEPSEEK_API_KEY="synthetic-loopback-only",
    )
    return dsh, env


# Preserve the production adapter configuration. The child has no real credential.
# Exercise real pressure compaction without manufacturing a million-token prompt.
PRELOAD = """
import {readFileSync,writeFileSync} from 'node:fs';
import {join} from 'node:path';
if (process.argv.includes('--profile') && process.env.PRESSURE === "1") {
  const f=join(process.env.DSH_HOME,"profiles/cairn/cordis.patch.yml");
  const rows=JSON.parse(readFileSync(f));
  const c=rows.find(x=>x.id==='compaction-basic').config;
  Object.assign(c,{thresholdRatio:0.001,retainTokens:0});
  writeFileSync(f,JSON.stringify(rows));
}
const request=globalThis.fetch;
globalThis.fetch=(url, options)=>{
  if (String(url)!=='https://api.deepseek.com/anthropic/v1/messages')
    throw new Error('Unexpected transport');
  if (options.method !== 'POST') throw new Error("Unexpected verb");
  const headers = new Headers(options.headers);
  headers.set("x-loopback-first-ms",String(performance.now()));
  options = {...options,headers};
  return request("http://127.0.0.1:PORT/anthropic/v1/messages",options);
};
"""


def invoke(dsh, server, repo, env, task):
    assert server.server_address[0] == "127.0.0.1"
    preload = Path(env["HOME"]) / "synthetic-transport.mjs"
    preload.write_text(PRELOAD.replace("PORT", str(server.server_port)))
    env = dict(env, NODE_OPTIONS=f"--import={preload.as_uri()}")
    return subprocess.run(
        [
            "node",
            dsh,
            "--profile",
            "cairn",
            "--permission-mode",
            "workspace-write",
            "--approval-policy",
            "never",
            "-",
        ],
        input=task,
        cwd=repo,
        env=env,
        capture_output=True,
        timeout=270,
    )


class Scripted(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        try:
            if self.path != "/anthropic/v1/messages" or self.server.finished:
                self.send_error(400)
                return
            data = self.rfile.read(int(self.headers["Content-Length"]))
            self.server.sizes.append(len(data))
            msg = json.loads(data)
            assert msg["model"] == "deepseek-flash"
            blocks_in = [
                b for m in msg["messages"] if m["role"] == "user" for b in m["content"]
            ]
            recalls = [
                b["text"] for b in blocks_in if b["type"] == "text" and MARKER in b["text"]
            ]
            results = [
                (b["tool_use_id"], blocks(b["content"]))
                for b in blocks_in
                if b["type"] == "tool_result"
            ]
            calls = self.server.choose(self.server.n, recalls, results)
            self.server.finished = not calls
            respond(self, self.server.n, calls, "DONE")
            self.server.n += 1
        except Exception as exc:
            self.server.failure = exc
            self.send_error(500)


def scripted(dsh, repo, env, task, choose, *, sizes=None):
    with HTTPServer(("127.0.0.1", 0), Scripted) as server:
        server.n, server.finished, server.failure = 0, False, None
        server.sizes = sizes if sizes is not None else []
        server.choose = choose
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            out = invoke(dsh, server, repo, env, task)
        finally:
            server.shutdown()
            thread.join()
        if server.failure:
            raise server.failure
        if not server.finished or out.returncode or out.stdout.strip() != b"DONE":
            raise RuntimeError(
                f"Local dsh failed after {server.n} requests, rc={out.returncode}"
            )
        return server.n
