"""Optional loopback check of the installed headless profile with a real Cairn reader.

No end-user credentials, coding tools, network provider, or tool execution.
Run only with a controlled local PostgreSQL test project and local dsh package.
"""

import json
import os
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from host import MARKER, SMOKE
from runtime import ROOT, G, J, W, read, source


class OneTurn(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests += 1
        assert self.path == "/anthropic/v1/messages" and msg["model"] == "deepseek-flash"
        content = [
            b["text"]
            for m in msg["messages"]
            if m["role"] == "user"
            for b in m["content"]
            if b.get("type") == "text" and MARKER in b["text"]
        ]
        assert len(content) == 1
        assert json.loads(content[0].splitlines()[-1]) == self.server.expected
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def send(t, **extra):
            data = json.dumps({"type": t, **extra})
            self.wfile.write(f"event: {t}\ndata: {data}\n\n".encode())

        send(
            "message_start",
            message=dict(
                id="test",
                type="message",
                role="assistant",
                model="deepseek-flash",
                content=[],
                usage={"input_tokens": 1, "output_tokens": 0},
            ),
        )
        send("content_block_start", index=0, content_block={"type": "text", "text": ""})
        send("content_block_delta", index=0, delta={"type": "text_delta", "text": "PROFILE_OK"})
        send("content_block_stop", index=0)
        send("message_delta", delta={"stop_reason": "end_turn"}, usage={"output_tokens": 1})
        send("message_stop")


def probe():
    os.umask(0o077)
    q = "22025"
    repo, _ = source(q)
    expected = json.loads(
        subprocess.check_output(
            [ROOT / ".venv/bin/python", "-I", "-B", G / "reader.py", q],
            input=json.dumps(dict(task=SMOKE, max_bytes=3800)).encode(),
            stderr=subprocess.DEVNULL,
        )
    )
    assert expected["evidence"]
    pg = read(W / "pg.json")["pg"]
    assert pg.startswith("postgresql://postgres:") and "@127.0.0.1:" in pg
    with (
        tempfile.TemporaryDirectory(dir=W) as tmp,
        HTTPServer(("127.0.0.1", 0), OneTurn) as server,
    ):
        home = Path(tmp)
        server.requests = 0
        server.expected = expected
        dsh = Path(os.environ["D"]) / ".bin/dsh"
        env = dict(
            HOME=tmp,
            PATH="/usr/local/bin:/usr/bin:/bin",
            LANG="C.UTF-8",
            DSH_HOME=str(home / "runtime"),
            CAIRN_CONFIG=str(repo.parent / "private/config.json"),
            CAIRN_DSN=pg + "dsh_source_" + q,
            OTEL_SDK_DISABLED="true",
        )
        cmd = ["node", J / "install.mjs", "--cairn", ROOT / ".venv/bin/cairn"]
        subprocess.run(cmd, env=env, capture_output=True, cwd=repo, check=True)
        folder = home / "runtime/profiles/cairn"
        path = folder / "cordis.patch.yml"
        patch = read(path)
        dummy = home / ".credentials.yaml"
        dummy.write_text(
            json.dumps({"version": 1, "refs": {"DEEPSEEK_API_KEY": "synthetic-local-only"}})
        )
        for row in patch:
            if row.get("id") == "llm-deepseek":
                row["config"].update(
                    baseURL=f"http://127.0.0.1:{server.server_port}/anthropic",
                    models=[{"id": "deepseek-flash", "contextWindow": 1048576}],
                )
            if row.get("id") == "credentials":
                row["config"] = {"path": str(dummy), "watch": False}
        patch.append({"id": "llm-retry", "disabled": True})
        path.write_text(json.dumps(patch))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            p = subprocess.run(
                [
                    "node",
                    dsh,
                    "--profile",
                    "cairn",
                    "--permission-mode",
                    "workspace-write",
                    "-",
                ],
                cwd=repo,
                env=env,
                input=SMOKE.encode(),
                capture_output=True,
                timeout=100,
            )
            print(
                "installed profile",
                p.returncode,
                "loopback requests",
                server.requests,
                "exact",
                p.stdout.strip() == b"PROFILE_OK",
            )
            assert (
                p.returncode == 0 and p.stdout.strip() == b"PROFILE_OK" and server.requests == 1
            )
        finally:
            server.shutdown()
            worker.join()


if __name__ == "__main__":
    probe()
