"""Private diagnostics. Neither exception text nor IPC data is a log field."""

import fcntl
import os
import subprocess
import time
from contextlib import contextmanager

from cryptography.exceptions import InvalidSignature

from cloud.codex.p15 import gate, identity
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import encode
from evaluation.development.flash.construction.trial.ledger import require

STAGES = {
    "restore",
    "verify",
    "reserve",
    "session",
    "request",
    "hold",
    "settled",
    "lost",
    "receive",
    "reconcile",
    "checkpoint",
    "grade",
    "commit",
    "close",
}
# Never interpolate exception arguments, even for known exception classes.
REASONS = {
    "IPC closed": "IPC_EOF",
    "Frame too large": "IPC_SIZE",
    "Unexpected wire configuration": "WIRE_POLICY",
    "Request size": "WIRE_SIZE",
    "Quota": "QUOTA",
    "Expired": "EXPIRED",
    "Insufficient balance": "RESERVE_LIMIT",
    "No authorized start": "START_LIMIT",
    "Ambiguous exchange": "AMBIGUOUS",
    "Unreconciled transport or policy failure": "METER_HALT",
    "Missing or mismatched reservation": "METER_MISMATCH",
    "Unreconciled relay": "RELAY_MISMATCH",
    "Request drift": "REQUEST_DRIFT",
    "Reply drift": "REPLY_DRIFT",
    "Unauthorized request": "REQUEST_POLICY",
    "Unexpected tool": "TOOL_POLICY",
    "Unexpected tool execution": "TOOL_ORDER",
    "Outstanding request": "OPEN_REQUEST",
    "Outstanding lease": "OPEN_LEASE",
    "HTTP or stream failure": "HTTP_STREAM",
    "Billing": "BILLING",
    "File outside release policy": "COLLECT_FILE",
    "Symlink outside release policy": "COLLECT_SYMLINK",
    "Changed a protected path": "COLLECT_SCOPE",
    "Changed the protected fixtures": "COLLECT_FIXTURE",
    "Interrupted or stale session": "STALE_SESSION",
    "No signed delivery": "OPEN_LEASE",
    "Wrong high-water mark": "STALE_CHECKPOINT",
}
ERRORS = {
    InvalidSignature: "SIGNATURE",
    ValueError: "VALIDATION",
    RuntimeError: "RUNTIME",
    PermissionError: "PERMISSION",
    BlockingIOError: "BUSY",
    TimeoutError: "TIMEOUT",
    FileNotFoundError: "MISSING",
    FileExistsError: "DUPLICATE",
    gate.NoResponse: "NO_RESPONSE",
    subprocess.CalledProcessError: "SUBPROCESS",
    subprocess.TimeoutExpired: "TIMEOUT",
}


class WorkerFailure(Exception):
    """Only accept the finite error vocabulary across the process boundary."""


def reason(exc):
    if type(exc) is WorkerFailure and len(exc.args) == 1:
        code = exc.args[0]
        if type(code) is str and code in {*ERRORS.values(), *REASONS.values(), "IO", "OTHER"}:
            return code
    if type(exc) in (ValueError, RuntimeError) and len(exc.args) == 1:
        value = exc.args[0]
        if type(value) is str and value in REASONS:
            return REASONS[value]
    return ERRORS.get(type(exc), "IO" if isinstance(exc, OSError) else "OTHER")


class Trace:
    def __init__(self, path, position=0, attempt=0):
        self.path = path
        self.position = position
        self.attempt = attempt
        self.last_request = 0

    def emit(self, stage, outcome, request=None, error=None):
        if request is None:
            request = self.last_request
        require(
            stage in STAGES
            and outcome in {"BEGIN", "OK", "ERROR"}
            and ledger.integer(self.position)
            and self.position <= len(ledger.SCHEDULE)
            and ledger.integer(self.attempt)
            and self.attempt <= ledger.STARTS
            and ledger.integer(request)
            and request <= 25,
            "Invalid event",
        )
        event = dict(
            time_ms=time.time_ns() // 1_000_000,
            position=self.position,
            attempt=self.attempt,
            request=request,
            stage=stage,
            outcome=outcome,
        )
        if error is not None:
            event["reason"] = reason(error)
        line = (encode(event) + "\n").encode()
        identity.check(self.path)
        fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            require(os.write(fd, line) == len(line), "Short event")
            os.fsync(fd)
        finally:
            os.close(fd)

    @contextmanager
    def at(self, stage, request=None, *, replay=False):
        if not replay:
            self.emit(stage, "BEGIN", request)
        try:
            yield
        except BaseException as exc:
            self.emit("verify" if replay else stage, "ERROR", request, exc)
            raise
        if not replay:
            self.emit(stage, "OK", request)


class TracedGate(gate.Gate):
    """Capture the first error before the HTTP handler converts it to a generic 403."""

    def __init__(self, folder, key, lease, slot, prompt, binding, transport, *, trace):
        require(lease["transport"] == transport.kind == "loopback", "Offline gate only")
        self.trace = trace
        super().__init__(folder, key, lease, slot, prompt, binding, transport)

    def exchange(self, n, grant, raw):
        request = n if ledger.integer(n, 1) and n <= 25 else 0
        self.trace.last_request = request
        try:
            with self.trace.at("request", request):
                return super().exchange(n, grant, raw)
        except BaseException:
            self.closed = True
            raise

    def record(self, name, data):
        super().record(name, data)
        if name != "grant":
            n, step = name.split(".")
            self.trace.emit(step, "OK", int(n))
