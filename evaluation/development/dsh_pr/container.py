#!/usr/local/bin/python3 -I
"""Container-side CLI, self-check recorder and loopback bridge. Contains no credential."""

import http.client
import json
import os
import re
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class Connection(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(340)
        self.sock.connect("/channel/io")


def post(route, payload):
    c = Connection("local")
    c.request("POST", route, payload)
    res = c.getresponse()
    if res.status != 200:
        sys.exit(70)
    return res.read()


def check(args):
    if not args or any(not re.fullmatch(r"[\w.]+", label) for label in args):
        sys.exit("Usage: check <Django test label> [more labels ...]")
    which = json.dumps({"labels": args}).encode()
    stamp = post("/start", which).decode("ascii")
    p = subprocess.run(
        [
            sys.executable,
            "/work/tests/runtests.py",
            "--parallel",
            "1",
            "--verbosity",
            "1",
            *args,
        ],
        cwd="/work",
    )
    post("/end", json.dumps({"id": stamp, "status": p.returncode}).encode())
    sys.exit(p.returncode)


class Local(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        if not 1 <= n <= 2_000_000 or self.path != "/anthropic/v1/messages":
            return self.send_error(403)
        conn = Connection("local")
        beta = self.headers.get("anthropic-beta", "")
        conn.request("POST", self.path, self.rfile.read(n), {"anthropic-beta": beta})
        with conn.getresponse() as res:
            self.send_response(res.status)
            self.send_header("Content-Type", res.getheader("Content-Type", "application/json"))
            self.send_header("Connection", "close")
            self.end_headers()
            for line in res:
                self.wfile.write(line)


def main():
    os.umask(0o077)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Local)
    home = Path("/tmp/.dsh")
    profile = home / "profiles" / "headless"
    profile.mkdir(parents=True)
    Path("/tmp/home").mkdir(exist_ok=True)
    root = "/opt/node_modules/.bin/dsh"
    # The native and assisted profiles differ only by the one plugin entry.
    patch = [
        {
            "id": "agent-default-model",
            "config": {"provider": "deepseek-official", "model": "deepseek-flash"},
        },
        {
            "id": "llm-deepseek",
            "config": {
                "baseURL": f"http://127.0.0.1:{srv.server_port}/anthropic",
                "thinking": "enabled",
                "maxTokens": 8192,
                "models": [
                    {"id": "deepseek-flash", "contextWindow": 1048576, "maxTokens": 8192}
                ],
            },
        },
        *(
            {"id": name, "disabled": True}
            for name in (
                "session-title-llm",
                "llm-retry",
                "tool-web",
                "tool-subagent",
                "tool-subagent-control",
                "tool-subagent-fork",
                "tool-workflow",
                "tool-goal",
            )
        ),
    ]
    if Path("/plugin/install.mjs").is_file():
        subprocess.run(
            [
                "node",
                "/plugin/install.mjs",
                "--home",
                home,
                "--name",
                "memory",
                "--cairn",
                "/lab/cairn",
                "--env-only",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        installed = profile.parent / "memory"
        (installed / "node_modules").rename(profile / "node_modules")
        patch += [
            a
            for a in json.loads((installed / "cordis.patch.yml").read_bytes())
            if "insert" in a
        ]
    (profile / "cordis.patch.yml").write_text(json.dumps(patch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    task = sys.stdin.buffer.read()
    # Only a nonsecret placeholder exists in the networkless, single-use container.
    env = dict(
        os.environ,
        DEEPSEEK_API_KEY="local-bridge-placeholder",
        DSH_HOME=str(home),
        HOME="/tmp/home",
        PATH="/lab:" + os.environ["PATH"],
        OTEL_SDK_DISABLED="true",
    )
    p = subprocess.run(
        [
            "node",
            root,
            "--profile",
            "headless",
            "--json",
            "--permission-mode",
            "workspace-write",
            "--approval-policy",
            "never",
            "-",
        ],
        input=task,
        env=env,
    )
    sys.exit(p.returncode)


if __name__ == "__main__":
    if Path(sys.argv[0]).name == "cairn":
        if sys.argv[1:] != ["dsh-recall"] or Path.cwd() != Path("/work"):
            sys.exit(2)
        sys.stdout.buffer.write(post("/recall", sys.stdin.buffer.read(65536)))
    elif Path(sys.argv[0]).name == "check":
        check(sys.argv[1:])
    else:
        main()
