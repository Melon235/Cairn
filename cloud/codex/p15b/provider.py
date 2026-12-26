"""The only holder of provider credentials. No redirects, retries or user-selected targets."""

import base64
import http.client
import re
import socket
import threading
import time

from cloud.codex.p15 import claim, gate, tls
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import digest, sha
from evaluation.development.flash.construction.trial.ledger import require

from .common import receive, send


class Response(http.client.HTTPResponse):
    # A TCP close after even an interim HTTP response is not an unanswered send.
    observed = False

    def _read_status(self):
        try:
            result = super()._read_status()
        except http.client.RemoteDisconnected:
            if self.observed:
                raise ValueError("Interrupted HTTP response") from None
            raise
        self.observed = True
        return result


def request(token, raw=None, deadline=None):
    balance = raw is None
    require(
        token and token.isascii() and all(32 < ord(c) < 127 for c in token), "Invalid binding"
    )
    conn = tls.connect()
    timer = None
    try:
        sock = conn.sock
        remaining = 10 if balance else deadline / 1000 - time.time()
        require(0 < remaining <= 1200, "Session deadline")
        sock.settimeout(remaining)

        def interrupt():
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        timer = threading.Timer(remaining, interrupt)
        timer.daemon = True
        timer.start()
        conn.response_class = Response
        headers = {"Host": tls.HOST, "Connection": "close"}
        if balance:
            headers["Authorization"] = "Bearer " + token
            conn.request("GET", "/user/balance", headers=headers)
        else:
            require(0 < len(raw) <= 131072 and token.encode() not in raw, "Invalid request")
            headers.update(
                {
                    "x-api-key": token,
                    "anthropic-version": gate.VERSION,
                    "content-type": "application/json",
                    "accept": "text/event-stream",
                }
            )
            conn.request("POST", "/anthropic/v1/messages", raw, headers)
        try:
            response = conn.getresponse()
        except http.client.RemoteDisconnected:
            if not balance and time.time() * 1000 < deadline and not timer.finished.is_set():
                raise gate.NoResponse from None
            raise
        with response:
            status = response.status
            if status != 200:
                return status, "", b""
            limit = 16384 if balance else gate.MAX_RESPONSE
            mime = response.getheader("Content-Type", "").split(";")[0].strip()
            require(
                mime == ("application/json" if balance else "text/event-stream"),
                "Unexpected content",
            )
            body = response.read(limit + 1)
            require(
                0 < len(body) <= limit
                and token.encode() not in body
                and (balance or time.time() * 1000 < deadline),
                "Bad reply",
            )
            if response.length is not None:
                require(response.length == 0, "Truncated HTTP body")
            return status, mime, body
    finally:
        if timer:
            timer.cancel()
        conn.close()


def activation(head, record, marker):
    return dict(purpose="consumed", parent=head, registration=digest(record), marker=marker)


def serve(stream, token, head, record):
    public = record["identity"]["public"]
    activation_record = receive(stream)
    marker = activation_record["payload"]["marker"]
    require(re.fullmatch("[0-9a-f]{40}", marker) and marker != head, "Invalid marker")
    claim.verify(activation_record, public, activation(head, record, marker))
    require(
        claim.remote() == marker
        and claim.git("rev-parse", marker + "^") == head
        and claim.git("diff", "--name-only", head, marker) == claim.MARKER,
        "Unconfirmed commit",
    )
    send("READY", stream)
    attempt = n = 0
    current = None
    while True:
        packet = receive(stream)
        if packet == "finish":
            send("CLOSED", stream)
            return
        lease, grant, hold = (packet[x] for x in ("lease", "grant", "hold"))
        if digest(lease) != current:
            attempt += 1
            n = 0
            current = digest(lease)
        n += 1
        require(
            lease["attempt"] == attempt <= ledger.STARTS
            and n <= 24
            and lease["transport"] == "official"
            and lease["open"] is True
            and lease["held"] == ledger.CAP
            and lease["deadline"] > time.time() * 1000,
            "Stale lease",
        )
        claim.verify(
            grant,
            public,
            dict(lease=current, route=tls.ENDPOINT, version=gate.VERSION, spec=packet["spec"]),
        )
        body = base64.b64decode(packet["wire"], validate=True)
        ceiling = hold["payload"]["ceiling"]
        require(
            ledger.integer(ceiling)
            and 0 <= lease["previous_nusd"] <= ceiling - ledger.CAP
            and ceiling <= ledger.LIMIT,
            "Insufficient reserve",
        )
        claim.verify(
            hold,
            public,
            dict(
                n=n,
                grant=digest(grant),
                step="hold",
                body=sha(body),
                reserve=ledger.CAP,
                ceiling=ceiling,
            ),
        )
        try:
            status, mime, reply = request(token, body, lease["deadline"])
        except gate.NoResponse:
            send({"lost": True}, stream)
            continue
        except Exception:
            send({"failure": "transport"}, stream)
            raise
        send(dict(status=status, mime=mime, reply=base64.b64encode(reply).decode()), stream)
        require(status == 200, "HTTP failure")


class Egress:
    kind = "official"

    def __init__(self, stream):
        self.stream = stream
        self.status = None
        self.counter = 0

    def exchange(self, raw):
        from .common import read

        self.counter += 1
        relay = self.relay
        hold = read(relay.folder / f"{self.counter}.hold")
        send(
            dict(
                grant=relay.grant,
                hold=hold,
                lease=relay.lease,
                spec=digest(relay.spec),
                wire=base64.b64encode(raw).decode(),
            ),
            self.stream,
        )
        result = receive(self.stream)
        if result == {"lost": True}:
            raise gate.NoResponse
        self.status = result.get("status")
        require(self.status is not None, "Transport failure")
        return self.status, result["mime"], base64.b64decode(result["reply"], validate=True)
