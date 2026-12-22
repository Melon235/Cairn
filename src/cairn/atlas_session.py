"""A short-lived private Atlas interpreter owned by a single trusted reader."""

import json
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from .errors import require
from .safety import digest

MAX_REPLY = 16 * 1024 * 1024
MAX_CALLS = 16
IDLE_SECONDS = 60
TIMEOUT = 180


def _receive(channel: socket.socket, deadline: float) -> bytes:
    data = bytearray()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        channel.settimeout(remaining)
        chunk = channel.recv(65536)
        if not chunk:
            return bytes(data)
        data.extend(chunk)
        require(len(data) <= MAX_REPLY, "INDEX_UNAVAILABLE")


class WorkerSession:
    """Serial, no requests queued or replayed. Each call has its own response and gateway."""

    def __init__(
        self, *, measure: bool = False, keep_models: bool = False, gpu_idle_seconds: int = 0
    ) -> None:
        require(
            type(gpu_idle_seconds) is int
            and 0 <= gpu_idle_seconds <= IDLE_SECONDS
            and not (gpu_idle_seconds and keep_models),
            "INVALID_REQUEST",
        )
        self.measure = measure or bool(gpu_idle_seconds)
        self.keep_models = keep_models or bool(gpu_idle_seconds)
        self.gpu_idle_seconds = gpu_idle_seconds
        self._request = threading.Lock()
        self._lock = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None
        self._control: socket.socket | None = None
        self._timer: threading.Timer | None = None
        self._identity = ""
        self._calls = 0
        self._last = 0.0
        self._closed = False

    def _detach(self) -> subprocess.Popen[bytes] | None:
        if self._timer:
            self._timer.cancel()
            self._timer = None
        if self._control:
            self._control.close()
            self._control = None
        process, self._process = self._process, None
        return process

    @staticmethod
    def _reap(process: subprocess.Popen[bytes] | None) -> None:
        if process is not None:
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    def _stop(self) -> None:
        self._reap(self._detach())

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._stop()

    def _expire(self) -> None:
        with self._lock:
            if self._timer is not threading.current_thread():
                return
            if self.gpu_idle_seconds:
                # Reap the lease owner before admitting a replacement.
                self._stop()
                return
            expired = self._detach()
        # The old channel is closed. Never hold admission while Python/CUDA exits.
        self._reap(expired)

    def _connect(self, command: list[str], root: Path, env: dict[str, str]) -> socket.socket:
        identity = digest([command, str(root), env])
        if (
            self._process is None
            or self._process.poll() is not None
            or self._identity != identity
            or self._calls >= MAX_CALLS
            or time.monotonic() - self._last >= (self.gpu_idle_seconds or IDLE_SECONDS)
        ):
            self._stop()
            self._control, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            with child:
                self._process = subprocess.Popen(
                    [
                        *command,
                        "--gpu-session" if self.gpu_idle_seconds else "--session",
                        str(child.fileno()),
                    ],
                    pass_fds=(child.fileno(),),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    cwd=root,
                    env=env,
                )
            self._identity, self._calls = identity, 0
        assert self._control is not None
        return self._control

    def request(
        self,
        command: list[str],
        root: Path,
        env: dict[str, str],
        data: bytes,
        fds: tuple[int, ...],
    ) -> dict[str, Any]:
        # Only another request is grounds for busy. An idle timer can briefly
        # own the state lock without a request being in flight.
        require(self._request.acquire(blocking=False), "INDEX_UNAVAILABLE")
        self._lock.acquire()
        try:
            require(
                not self._closed and not (self.gpu_idle_seconds and fds), "INDEX_UNAVAILABLE"
            )
            if self._timer:
                self._timer.cancel()
            control = self._connect(command, root, env)
            parent, child = socket.socketpair()
            deadline = time.monotonic() + TIMEOUT
            with parent, child:
                control.settimeout(TIMEOUT)
                sent = socket.send_fds(control, [b"Q"], [child.fileno(), *fds])
                require(sent == 1, "INDEX_UNAVAILABLE")
                child.close()
                parent.settimeout(TIMEOUT)
                parent.sendall(data)
                parent.shutdown(socket.SHUT_WR)
                result = json.loads(_receive(parent, deadline))
            require(isinstance(result, dict), "INDEX_UNAVAILABLE")
            self._calls += 1
            self._last = time.monotonic()
            delay = self.gpu_idle_seconds or IDLE_SECONDS
            if self.gpu_idle_seconds and self._calls >= MAX_CALLS:
                delay = 0
            self._timer = threading.Timer(delay, self._expire)
            self._timer.daemon = True
            self._timer.start()
            return dict(result)
        except BaseException:
            # Dispatch may have consumed an HTTP reservation. Never retry here.
            self._stop()
            raise
        finally:
            self._lock.release()
            self._request.release()
