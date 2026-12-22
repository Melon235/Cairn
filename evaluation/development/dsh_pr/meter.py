"""Single-route host meter. Opt in explicitly. Never forward ambient cookies, IDs or headers."""

import datetime
import fcntl
import http.client
import json
import os
import re
import stat
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass

from runtime import W, read, write

MODEL = "deepseek-flash"
FIELDS = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "output_tokens",
)
HOST = "api.deepseek.com"
ROUTE = "/anthropic/v1/messages"
VERSION = "2023-06-01"


def charge(usage):
    """Billionths of USD, peak tariff, rounding done only for reporting."""
    return (
        300 * (usage["input_tokens"] + usage.get("cache_creation_input_tokens", 0))
        + 6 * usage.get("cache_read_input_tokens", 0)
        + 1200 * usage["output_tokens"]
    )


def reserve(body_size, max_output):
    return 300 * (body_size + 32768) + 1200 * max_output


def connection():
    # A WSL environment may route HTTPS via a local CONNECT proxy. Keep TLS
    # verification against the official host and never use proxy credentials.
    proxy = getproxies().get("https")
    if proxy and not proxy_bypass(HOST):
        url = urlsplit(proxy)
        if (
            url.scheme != "http"
            or url.username
            or not url.hostname
            or url.path not in ("", "/")
        ):
            raise ValueError("Unsupported HTTPS proxy settings")
        conn = http.client.HTTPSConnection(url.hostname, url.port or 80, timeout=20)
        conn.set_tunnel(HOST, 443)
    else:
        conn = http.client.HTTPSConnection(HOST, timeout=20)
    return conn


def credential():
    import yaml

    p = Path.home() / ".dsh/.credentials.yaml"
    with os.fdopen(os.open(p, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
        mode = os.fstat(f.fileno())
        if not stat.S_ISREG(mode.st_mode) or mode.st_uid != os.getuid() or mode.st_mode & 0o077:
            raise PermissionError
        try:
            cfg = yaml.safe_load(f)
            key = cfg["refs"]["DEEPSEEK_API_KEY"]
            if cfg["version"] != 1 or not re.fullmatch(r"[!-~]{12,512}", key):
                raise ValueError
        except Exception:
            raise ValueError("Invalid local credential binding") from None
    return key


def collect(line, row):
    """Use last cumulative values for each field, as the native Messages adapter does."""
    if not line.startswith(b"data:"):
        return
    if not (
        b'"message_start"' in line
        or b'"message_delta"' in line
        or b'"message_stop"' in line
        or b'"error"' in line
    ):
        return
    e = json.loads(line[5:])
    if e.get("type") == "message_stop":
        row["completed"] = True
    elif e.get("type") in ("message_start", "message_delta"):
        part = e.get("message", e)
        if "model" in part and re.fullmatch(r"[a-zA-Z0-9-_.]{1,80}", part["model"]):
            row["provider_model"] = part["model"]
        if "stop_reason" in e.get("delta", {}):
            why = e["delta"]["stop_reason"]
            if why in ("end_turn", "stop_sequence", "tool_use", "max_tokens", "refusal"):
                row["stop"] = why
        for k, v in part.get("usage", {}).items():
            if k in FIELDS and type(v) is int and v >= 0:
                row["usage"][k] = v
    elif e.get("type") == "error":
        row["stream_error"] = True


class Meter:
    """Lock between allocation and response to make the aggregate ceiling restart-safe."""

    def __init__(self, slot, policy):
        self.slot = slot
        self.policy = policy
        self.block = None
        self.path = W / "meter.json"
        self.count = 0

    def deny(self, reason):
        self.block = reason
        raise PermissionError

    def forward(self, handler, data, payload):
        if self.block:
            self.deny(self.block)
        if (
            payload["model"] != MODEL
            or not payload["stream"]
            or any(
                tool.get("type", "custom") not in ("custom", None)
                for tool in payload.get("tools", [])
            )
        ):
            self.deny("ROUTE")
        beta = handler.headers.get("anthropic-beta", "")
        if beta and beta != "mid-conversation-tool-changes-2026-07-01":
            self.deny("BETA")
        headers = {
            "content-type": "application/json",
            "accept": "text/event-stream",
            "anthropic-version": VERSION,
        }
        if beta:
            headers["anthropic-beta"] = beta
        with (W / "meter.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            ledger = read(self.path) if self.path.exists() else []
            allowance = reserve(len(data), payload["max_tokens"])
            used = sum(r["accounted"] for r in ledger)
            attempts = sum(r["slot"] == self.slot for r in ledger)
            if attempts >= self.policy["per_session"] or len(ledger) >= self.policy["calls"]:
                self.deny("CALL_CAP")
            if used + allowance > self.policy["nano_usd"]:
                self.deny("COST_CAP")
            headers["x-api-key"] = credential()
            now = datetime.datetime.now(datetime.UTC)
            row = dict(
                ordinal=len(ledger) + 1,
                slot=self.slot,
                utc=now.isoformat(),
                model=MODEL,
                bytes=len(data),
                reserved=allowance,
                accounted=allowance,
                usage={},
                completed=False,
                thinking=payload.get("thinking", {}).get("type") == "enabled",
            )
            ledger.append(row)
            write(self.path, ledger)
            self.count += 1
            start = time.monotonic()
            conn = connection()
            try:
                conn.connect()
                row["tls"] = True
                conn.sock.settimeout(210)
                conn.request("POST", ROUTE, body=data, headers=headers)
                row["posted"] = True
                with conn.getresponse() as res:
                    row["status"] = res.status
                    if res.status != 200 or "text/event-stream" not in res.getheader(
                        "content-type", ""
                    ):
                        self.deny("HTTP_" + str(res.status))
                    handler.headers_for(200, "text/event-stream")
                    for line in res:
                        collect(line, row)
                        handler.wfile.write(line)
                missing = not {"input_tokens", "output_tokens"} <= row["usage"].keys()
                if not row["completed"] or missing or row.get("stream_error"):
                    self.deny("INCOMPLETE")
                amount = charge(row["usage"])
                row["accounted"] = amount
                if amount > allowance:
                    self.deny("RESERVE")
                if "flash" not in row.get("provider_model", "").lower():
                    self.deny("MODEL")
            except Exception as ex:
                row["failure"] = self.block or type(ex).__name__
                self.block = row["failure"]
                raise
            finally:
                conn.close()
                row["seconds"] = round(time.monotonic() - start, 3)
                write(self.path, ledger)
