"""Per-position admission, independent request accounting and signed receipts."""

import http.client
import json
import os
import re
import socketserver
import subprocess
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import digest, encode, sha
from evaluation.development.flash.construction.trial.ledger import require
from evaluation.development.flash.pilot.billing import price

from .claim import signed, verify
from .identity import check, exclusive, sync
from .tls import ENDPOINT

VERSION = "2023-06-01"
MAX_RESPONSE = 4194304


def no_duplicates(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "Duplicate JSON fields")
    return data


def review(kind, raw, **extra):
    output = subprocess.run(
        ["node", Path(__file__).with_name("review.mjs")],
        input=encode(dict(kind=kind, body=raw.decode(), **extra)).encode(),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={"PATH": "/usr/local/bin:/usr/bin:/bin"},
        timeout=10,
        check=True,
    )
    return json.loads(output.stdout)


def check_body(raw, spec, n):
    require(0 < len(raw) <= 131072, "Request size")
    data = json.loads(raw, object_pairs_hook=no_duplicates)
    material = encode(data)
    require(
        data["model"] == "deepseek-flash"
        and data["thinking"] == {"type": "disabled"}
        and data["stream"] is True
        and data["max_tokens"] == 2048
        and isinstance(data["messages"], list)
        and data["messages"]
        and not re.search(
            r"/workspace/|protocol\.json|YARD_SPEC|DEEPSEEK_API_KEY|postgres(?:ql)?://",
            material,
            re.I,
        )
        and (
            n != 1
            or all(
                item["role"] == "user" and all(b["type"] == "text" for b in item["content"])
                for item in data["messages"]
            )
        ),
        "Unexpected wire configuration",
    )
    report = review("request", raw, spec=spec, n=n)
    require(report["body_sha256"] == sha(raw), "Wire digest")
    return report


class Gate:
    """The controller allocates one gate per exclusive lease. No replay API."""

    def __init__(self, folder, key, lease, slot, prompt, binding, transport):
        self.key = key
        self.public = key.public_key().public_bytes_raw().hex()
        self.lease = lease
        self.folder = folder
        self.slot = slot
        self.arm = slot["arm"]
        self.spec = dict(arm=self.arm, tools=ledger.tools(self.arm), prompt=prompt)
        position = lease["position"]
        require(
            lease["open"] is True
            and lease["held"] == ledger.CAP
            and ledger.integer(position, 1)
            and position <= len(ledger.SCHEDULE)
            and slot == ledger.SCHEDULE[position - 1]
            and ledger.integer(lease["attempt"], position)
            and lease["attempt"] <= min(ledger.STARTS, position + ledger.RETRIES)
            and ledger.integer(lease["deadline"], 1)
            and ledger.integer(lease["previous_nusd"])
            and re.fullmatch("[0-9a-f]{64}", binding)
            and lease["transport"] == transport.kind
            and transport.kind in ("loopback", "official")
            and lease["slot"] in {ledger.name(slot), ledger.name(slot) + "-retry"}
            and lease["contract"] == binding
            and 0 <= lease["previous_nusd"] <= ledger.LIMIT - ledger.CAP,
            "Invalid session lease",
        )
        self.transport = transport
        self.grant = signed(
            dict(lease=digest(lease), route=ENDPOINT, spec=digest(self.spec), version=VERSION),
            key,
        )
        folder.mkdir(mode=0o700)
        sync(folder.parent)
        self.wire = []
        self.replies = []
        self.sent = []
        self.spent = self.output = 0
        self.lock = threading.Lock()
        self.closed = False
        self.lost = False
        self.reconciled = False
        self.record("grant", self.grant)

    def record(self, name, data):
        exclusive(self.folder / name, encode(data).encode())

    def proof(self, n, step, fields):
        return signed(dict(grant=digest(self.grant), n=n, step=step, **fields), self.key)

    def exchange(self, n, grant, raw):
        if not self.lock.acquire(blocking=False):
            self.closed = True
            raise PermissionError("Concurrent send")
        try:
            require(not self.closed and grant == digest(self.grant), "Closed route")
            require(
                type(n) is int
                and n == len(self.sent) + 1
                and n <= 24
                and self.output + 2048 <= 24576,
                "Quota",
            )
            seen = check_body(raw, self.spec, n)
            require(grant not in encode(json.loads(raw)), "Grant in payload")
            ceiling = self.lease["previous_nusd"] + self.spent + ledger.CAP
            require(ceiling <= ledger.LIMIT, "Insufficient balance")
            require(time.time_ns() // 1000000 < self.lease["deadline"], "Expired")
            hold = dict(reserve=ledger.CAP, ceiling=ceiling)
            self.record(f"{n}.hold", self.proof(n, "hold", dict(body=sha(raw), **hold)))
            self.wire.append(dict(n=n, **hold))
            self.sent.append(seen)
            require(not self.closed, "Concurrent send")
            try:
                status, mime, body = self.transport.exchange(raw)
            except NoResponse:
                # A missing status is not a retry grant. Reconcile the whole transcript.
                self.lost = (
                    n == 1
                    and not self.closed
                    and not seen["delivered"]
                    and not self.lease["slot"].endswith("-retry")
                )
                self.record(f"{n}.lost", self.proof(n, "lost", dict(upper=ledger.CAP)))
                raise
            require(
                status == 200
                and mime.split(";")[0].strip() == "text/event-stream"
                and 0 < len(body) <= MAX_RESPONSE,
                "HTTP or stream failure",
            )
            result = review("reply", body)
            charge = price(result["usage"])
            require(
                0 <= charge <= ledger.CAP and result["model"].lower() in ledger.MODELS,
                "Billing",
            )
            require(not self.closed, "Concurrent send")
            fields = dict(reply_sha256=sha(body), charge=charge, **result)
            self.record(f"{n}.settled", self.proof(n, "settled", fields))
            self.replies.append(fields)
            self.wire.append(dict(n=n, charge=charge))
            self.output += result["usage"]["output_tokens"]
            self.spent += charge
            return body
        except BaseException:
            self.closed = True
            raise
        finally:
            self.lock.release()

    def reconcile(self, raw):
        require(not self.reconciled and (not self.closed or self.lost), "Ambiguous exchange")
        self.reconciled = True
        self.closed = True
        bill = ledger.inspect(raw, self.arm, self.lease["previous_nusd"])
        require(
            bill["lost"] == self.lost
            and raw["meter"] == self.wire
            and bill["known_nusd"] == self.spent
            and bill["requests"] == len(self.sent)
            and len(self.sent) == len(self.replies) + int(self.lost),
            "Unreconciled relay",
        )
        expected = {"grant"}
        check(self.folder, directory=True)
        check(self.folder / "grant")
        require(
            (self.folder / "grant").read_bytes() == encode(self.grant).encode(), "Grant drift"
        )
        for n, event in enumerate((r for r in raw["events"] if r["type"] == "request"), 1):
            require(self.sent[n - 1].items() <= event.items(), "Request drift")
            fields = dict(
                body=event["body_sha256"],
                reserve=ledger.CAP,
                ceiling=self.wire[2 * n - 2]["ceiling"],
            )
            expected.add(f"{n}.hold")
            self.verify(n, "hold", fields)
        if self.lost:
            expected.add("1.lost")
            self.verify(1, "lost", dict(upper=ledger.CAP))
        for n, event in enumerate((r for r in raw["events"] if r["type"] == "settled"), 1):
            fields = dict(
                charge=price(event["usage"]),
                **{k: event[k] for k in ("reply_sha256", "model", "why", "usage")},
            )
            require(fields == self.replies[n - 1], "Reply drift")
            expected.add(f"{n}.settled")
            self.verify(n, "settled", fields)
        require({p.name for p in self.folder.iterdir()} == expected, "Receipt set changed")
        return bill

    def verify(self, n, step, fields):
        path = self.folder / f"{n}.{step}"
        check(path)
        data = json.loads(path.read_bytes(), object_pairs_hook=no_duplicates)
        verify(data, self.public, dict(grant=digest(self.grant), n=n, step=step, **fields))


class NoResponse(Exception):
    """Transport closed before any response status."""


class Loopback:
    kind = "loopback"

    def __init__(self, port):
        require(type(port) is int and 0 < port < 65536, "Expected a local scripted port")
        self.port = port

    def exchange(self, raw):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            conn.request(
                "POST",
                "/anthropic/v1/messages",
                raw,
                {
                    "anthropic-version": VERSION,
                    "x-api-key": "synthetic-loopback-only",
                    "content-type": "application/json",
                },
            )
            try:
                res = conn.getresponse()
            except http.client.RemoteDisconnected:
                raise NoResponse from None
            return res.status, res.getheader("Content-Type", ""), res.read(MAX_RESPONSE + 1)
        finally:
            conn.close()


@contextmanager
def channel(gate, path):
    """Single-use IPC channel, not a general purpose HTTP proxy."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            try:
                self.connection.settimeout(10)
                size = int(self.headers["Content-Length"])
                require(
                    self.path == "/messages"
                    and len(self.headers.get_all("Content-Length")) == 1
                    and len(self.headers.get_all("x-yard-sequence", [])) == 1
                    and len(self.headers.get_all("x-yard-grant", [])) == 1
                    and "Transfer-Encoding" not in self.headers
                    and 0 < size <= 131072,
                    "Bad IPC envelope",
                )
                body = self.rfile.read(size)
                require(len(body) == size, "Short request")
                reply = gate.exchange(
                    int(self.headers["x-yard-sequence"]), self.headers["x-yard-grant"], body
                )
            except NoResponse:
                self.close_connection = True
                return
            except Exception:
                gate.closed = True
                self.send_error(403)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

    with socketserver.UnixStreamServer(str(path), Handler) as server:
        os.chmod(path, 0o600)
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            thread.join()
            path.unlink()
