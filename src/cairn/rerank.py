"""Operator-only reranking policy, durable reservations and restricted HTTPS.

The local worker has no API credential or Internet capability. It can submit at
most two bounded packets over a private socket, only for this retrieval.
"""

import json
import os
import re
import socket
import sqlite3
import stat
import subprocess
import sys
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Never

from .errors import CairnError, require
from .rerank_http import HOST, MAX_RESPONSE
from .safety import safe_path, scan, sha

MODEL = "deepseek-flash"
MAX_BODY = 24576
_HTTP_SCRIPT = Path(__file__).with_name("rerank_http.py")
# Upper tariff (peak, no cache hits) in USD billionths per token.
# Allow a full byte per input token and 8192 tokens for message framing.
INPUT_LIMIT = 32768
OUTPUT_LIMIT = 256
RESERVE = INPUT_LIMIT * 300 + OUTPUT_LIMIT * 1200
_TARGET = {
    "PROVIDER": "deepseek",
    "BASE_URL": "https://" + HOST,
    "MODEL": MODEL,
    "THINKING": "disabled",
    "RESPONSE_FORMAT": "json_object",
    "SDK_MAX_RETRIES": "0",
}
_FIELDS = _TARGET.keys() | {
    "API_KEY",
    "ALLOW_REMOTE",
    "DATA_SCOPE",
    "MAX_REQUESTS",
    "MAX_COST_USD",
    "MAX_HTTP_ATTEMPTS",
    "TIMEOUT_SECONDS",
}


def _private(path: Path, mode: int) -> None:
    info = safe_path(path).stat()
    require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == mode)
    if mode == 0o600:
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)


def _values(path: Path) -> dict[str, str]:
    require(path.is_absolute())
    _private(path.parent, 0o700)
    _private(path, 0o600)
    with path.open("rb") as src:
        data = src.read(16385)
    require(len(data) <= 16384 and b"\x00" not in data and b"\r" not in data)
    values: dict[str, str] = {}
    for line in data.decode().split("\n"):
        if not line.strip() or line.startswith("#"):
            continue
        name, sep, value = line.partition("=")
        key = name.removeprefix("CAIRN_RERANK_")
        require(sep and key != name and key not in values)
        values[key] = value
    require(values.keys() - {"KEY_FILE"} == _FIELDS and _TARGET.items() <= values.items())
    return values


def _limits(v: dict[str, str]) -> tuple[int, int]:
    require(v["MAX_HTTP_ATTEMPTS"] in {"1", "2"})
    require(re.fullmatch(r"[1-9][0-9]?", v["TIMEOUT_SECONDS"]))
    require(int(v["TIMEOUT_SECONDS"]) <= 60)
    return int(v["MAX_HTTP_ATTEMPTS"]), int(v["TIMEOUT_SECONDS"])


def _invalid_constant(_: str) -> Never:
    raise ValueError("non-JSON number")


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


@dataclass(frozen=True)
class Grant:
    path: Path
    attempts: int
    timeout: int
    requests: int
    nanos: int
    key: str = field(repr=False)

    @classmethod
    def load(cls, path: Path, scope: str) -> "Grant":
        v = _values(path)
        require(v["ALLOW_REMOTE"] == "1" and scope in v["DATA_SCOPE"].split(","))
        attempts, timeout = _limits(v)
        require(re.fullmatch(r"[1-9][0-9]{0,8}", v["MAX_REQUESTS"]))
        amount = v["MAX_COST_USD"]
        require(re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,9})?", amount))
        units, _, part = amount.partition(".")
        nanos = int(units + part.ljust(9, "0"))
        require(nanos > 0)
        key = v["API_KEY"]
        if "KEY_FILE" in v:
            # Explicit reuse for a dedicated grant, without copying a key.
            require(not key)
            key = _values(Path(v["KEY_FILE"]))["API_KEY"]
        require(
            key and key.isascii() and key.isprintable() and not any(c.isspace() for c in key)
        )
        return cls(
            path,
            attempts,
            timeout,
            int(v["MAX_REQUESTS"]),
            nanos,
            key,
        )

    @property
    def ledger(self) -> Path:
        return safe_path(self.path.parent / "rerank-usage.sqlite3")

    def reserve(self) -> int | None:
        """One transaction per HTTP attempt. No refunds, including on process loss."""
        path = self.ledger
        os.close(os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600))
        _private(path, 0o600)
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS attempts ("
                "id INTEGER PRIMARY KEY, started TEXT DEFAULT CURRENT_TIMESTAMP, "
                "reserved INTEGER NOT NULL, result TEXT DEFAULT 'UNKNOWN', "
                "input_tokens INTEGER, output_tokens INTEGER)"
            )
            count, total, over = conn.execute(
                "SELECT count(*),coalesce(sum(reserved),0),max(result='OVER_LIMIT') FROM attempts"
            ).fetchone()
            if over or count >= self.requests or total + RESERVE > self.nanos:
                return None
            cur = conn.execute("INSERT INTO attempts(reserved) VALUES (?)", (RESERVE,))
            return cur.lastrowid

    def settle(self, row: int, status: str, data: bytes) -> tuple[int, int] | None:
        tokens: tuple[int, int] | None = None
        if status == "OK":
            try:
                usage = json.loads(
                    data, object_pairs_hook=_unique, parse_constant=_invalid_constant
                )["usage"]
                a, b = usage["prompt_tokens"], usage["completion_tokens"]
                if type(a) is int and type(b) is int and min(a, b) >= 0:
                    if a > INPUT_LIMIT or b > OUTPUT_LIMIT:
                        status = "OVER_LIMIT"
                    elif (
                        type(usage.get("total_tokens")) is int
                        and usage["total_tokens"] == a + b
                    ):
                        tokens = a, b
                if status == "OK" and not tokens:
                    status = "UNKNOWN"
            except (CairnError, KeyError, TypeError, ValueError, RecursionError):
                status = "UNKNOWN"
        with closing(sqlite3.connect(self.ledger)) as conn, conn:
            conn.execute(
                "UPDATE attempts SET result=?,input_tokens=?,output_tokens=? WHERE id=?",
                (status, *(tokens or (None, None)), row),
            )
        return tokens


def _post(grant: Grant, body: bytes) -> tuple[str, bytes]:
    # A socket inactivity timeout does not bound DNS or a trickling reply.
    # subprocess.run kills and waits for this one attempt on the total deadline.
    header = json.dumps([grant.key, grant.timeout]).encode() + b"\n"
    try:
        process = subprocess.run(
            [sys.executable, "-I", "-S", "-B", _HTTP_SCRIPT],
            input=header + body,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=grant.timeout,
            env={"LANG": "C.UTF-8"},
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "TIMEOUT", b""
    status, sep, data = process.stdout.partition(b" ")
    if (
        process.returncode != 0
        or not sep
        or status not in {b"OK", b"NETWORK", b"HTTP", b"TIMEOUT"}
        or len(data) > MAX_RESPONSE + 1
    ):
        return "NETWORK", b""
    return status.decode("ascii"), data


@dataclass(frozen=True)
class Gateway:
    grant: Grant | None
    scope: str
    query: str = field(repr=False)
    hits: frozenset[str]
    still_current: Callable[[], bool]
    limits: tuple[int, int]
    usage: list[tuple[int, int] | None] = field(default_factory=list)

    @classmethod
    def for_request(
        cls, scope: str, query: str, hits: frozenset[str], still_current: Callable[[], bool]
    ) -> "Gateway | None":
        path = os.getenv("CAIRN_RERANK_ENV")
        if path is None:
            return None  # Existing offline BGE installations.
        limits = (2, 30)
        try:
            limits = _limits(_values(Path(path)))
            grant = Grant.load(Path(path), scope)
        except (CairnError, ValueError, OSError):
            grant = None
        return cls(grant, scope, query, hits, still_current, limits)

    def totals(self) -> dict[str, int]:
        # Only this gateway issued HTTP requests. Include usage from replies
        # that arrived too late for the worker to use their permutation.
        used = [tokens for tokens in self.usage if tokens is not None]
        return dict(
            attempts=len(self.usage),
            missing_usage=len(self.usage) - len(used),
            prompt_tokens=sum(t[0] for t in used),
            completion_tokens=sum(t[1] for t in used),
        )

    def _check_body(self, body: bytes) -> None:
        require(0 < len(body) <= MAX_BODY)
        request = json.loads(body, object_pairs_hook=_unique, parse_constant=_invalid_constant)
        messages = request.pop("messages")
        require(
            request
            == {
                "model": MODEL,
                "response_format": {"type": "json_object"},
                "thinking": {"type": "disabled"},
                "stream": False,
                "max_tokens": OUTPUT_LIMIT,
            }
        )
        require(isinstance(messages, list) and len(messages) == 2)
        for message, role in zip(messages, ("system", "user"), strict=True):
            require(isinstance(message, dict) and set(message) == {"role", "content"})
            require(message["role"] == role and isinstance(message["content"], str))
            scan(message["content"].encode())
        require(len(messages[0]["content"]) <= 512)
        data = json.loads(
            messages[1]["content"], object_pairs_hook=_unique, parse_constant=_invalid_constant
        )
        require(set(data) == {"task", "candidates"} and data["task"] == self.query)
        scan(self.query.encode())
        candidates = data["candidates"]
        require(isinstance(candidates, list) and 1 <= len(candidates) <= 20)
        for i, candidate in enumerate(candidates, 1):
            require(isinstance(candidate, dict) and set(candidate) == {"id", "text"})
            require(candidate["id"] == f"p{i}" and isinstance(candidate["text"], str))
            scan(candidate["text"].encode())
            require(sha(candidate["text"].encode()) in self.hits)

    def exchange(self, body: bytes) -> bytes:
        grant = self.grant
        if grant is None:
            return b"POLICY"
        try:
            self._check_body(body)
            require(grant.key.encode() not in body)
            require(Grant.load(grant.path, self.scope) == grant and self.still_current())
            row = grant.reserve()
        except (
            CairnError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            RecursionError,
            OSError,
            sqlite3.Error,
        ):
            return b"POLICY"
        if row is None:
            return b"BUDGET"
        self.usage.append(None)
        try:
            status, data = _post(grant, body)
        except TimeoutError:
            status, data = "TIMEOUT", b""
        except OSError:
            status, data = "NETWORK", b""
        try:
            self.usage[-1] = grant.settle(row, status, data)
        except (OSError, sqlite3.Error):
            # The reservation was committed before dispatch and remains charged.
            return b"HTTP"
        return b"OK " + data if status == "OK" else status.encode("ascii")

    def serve(self, channel: socket.socket) -> None:
        try:
            for i in range(self.grant.attempts if self.grant else 1):
                packet = channel.recv(MAX_BODY + 2)
                if not packet or packet[0] != i:
                    return
                channel.sendall(packet[:1] + self.exchange(packet[1:]))
        except OSError:
            return
