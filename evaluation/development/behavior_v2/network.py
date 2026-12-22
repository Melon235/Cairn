"""One real browser and a loopback peer. Observe disconnect before page teardown."""

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import sync_playwright

WEB = Path("src/atlasrag/server/web")
STATIC = {
    "/": ("index.html", "text/html"),
    "/static/app.css": ("app.css", "text/css"),
    "/static/app.js": ("app.js", "text/javascript"),
}


class Local(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, data=b"", kind="application/json"):
        if isinstance(data, dict):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in STATIC:
            name, kind = STATIC[path]
            return self.reply(200, (WEB / name).read_bytes(), kind + "; charset=utf-8")
        if path == "/api/v1/status":
            return self.reply(
                200,
                dict(
                    mode="SERVING",
                    ready=True,
                    knowledge_verified=True,
                    active_queries=0,
                    dependencies=dict.fromkeys(
                        ["postgres", "milvus", "redis", "searxng", "embedding", "reranker"],
                        "HEALTHY",
                    ),
                    query_cache="ACTIVE",
                    pipeline_fingerprint="p",
                    runtime_fingerprint="r",
                    checked_at="2026-11-30T00:00:00Z",
                ),
            )
        self.reply(404)

    def do_DELETE(self):
        self.reply(204)

    def do_POST(self):
        if self.path != "/api/v1/sessions":
            return self.reply(404)
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.posts += 1
        seq = self.server.posts
        if seq == 2:
            self.send_response(self.server.code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "800")
            self.end_headers()
            self.wfile.write(b'{"session_id":')
            self.wfile.flush()
            self.server.sent.set()
            self.connection.settimeout(12)
            try:
                if self.connection.recv(1) == b"":
                    self.server.dropped.set()
            except ConnectionResetError:
                self.server.dropped.set()
            except TimeoutError:
                pass
            return
        self.reply(
            201,
            dict(
                session_id="web_" + str(seq).zfill(32),
                client_kind="web",
                created_at="2026-11-30T00:00:00Z",
                expires_at="2026-11-30T01:00:00Z",
            ),
        )


@pytest.mark.parametrize("status", [201, 503])
def test_hung_session_body(status):
    with ThreadingHTTPServer(("127.0.0.1", 0), Local) as srv, sync_playwright() as pw:
        srv.posts, srv.code, srv.sent, srv.dropped = 0, status, Event(), Event()
        Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_port}/"
        browser = pw.chromium.launch(headless=True, args=["--disable-background-networking"])
        ctx = browser.new_context(service_workers="block")
        ctx.route(
            "**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort()
        )
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)[:150]))
        sid = "document.getElementById('session-id-display').textContent"
        button = page.locator("#new-session-btn")
        observed = dict(status=status, chromium=browser.version, errors=errors, recovered=False)
        try:
            page.goto(base, timeout=5000)
            page.wait_for_function(f"{sid}.endsWith('01')", timeout=4500)
            started = time.monotonic()
            button.click(timeout=2000)
            for _ in range(40):
                if srv.sent.is_set():
                    break
                page.wait_for_timeout(50)
            assert srv.sent.is_set()
            page.wait_for_function(
                "!document.getElementById('new-session-btn').disabled && "
                f"['none','—'].includes({sid})",
                timeout=7100,
            )
            observed["released_ms"] = round((time.monotonic() - started) * 1000)
            button.click(timeout=1500)
            page.wait_for_function(f"{sid}.endsWith('03')", timeout=1500)
            page.wait_for_timeout(250)
            observed["recovered"] = True
            assert 4500 <= observed["released_ms"] < 7100
            assert srv.posts == 3 and srv.dropped.is_set()
            assert not button.is_disabled() and not errors
        finally:
            observed.update(disconnected=srv.dropped.is_set(), posts=srv.posts)
            print(json.dumps(observed))
            ctx.close()
            browser.close()
            srv.shutdown()
