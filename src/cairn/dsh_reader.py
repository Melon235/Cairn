"""Explicit foreground reader for separate dsh invocations on one trusted checkout."""

import os
import secrets
import signal
import socket
import stat
import struct
import time
from collections import deque
from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from .atlas_session import MAX_CALLS, WorkerSession
from .binding import registration
from .dsh_detail import DetailRequest, read_detail
from .dsh_recall import Recall, recall
from .dsh_search import HistoryTerms
from .errors import CairnError, require
from .models import Model
from .safety import canonical, digest, safe_path, scan
from .service import MemoryService

MAX_BYTES = 131072


class Frame(Model):
    protocol: int = Field(strict=True, ge=1, le=1)
    command: Literal["dsh-recall", "dsh-read"]
    cwd: str
    retrieval: Literal["lexical", "vector", "atlas-required", "auto"]
    input: dict[str, Any]
    turn: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


def _address(detail: DetailRequest) -> str:
    return digest(detail.model_dump(mode="json", exclude={"offset"}))


def _addresses(memory: dict[str, Any], request: Recall) -> set[str]:
    if not request.details:
        return set()
    return {
        _address(
            DetailRequest(
                revision=memory["revision"],
                snapshot=memory["snapshot"],
                scope=request.scope,
                id=item.get("id") or item["page_id"],
                version=item.get("version") or item["page_version"],
                section_id=item.get("section_id"),
            )
        )
        for group in ("evidence", "wiki", "more")
        for item in memory.get(group, [])
    }


class Reader:
    """Retain a worker and recent opaque detail permissions. Never reuse a view."""

    def __init__(
        self, service: MemoryService, config: Path, mode: str, session: WorkerSession
    ) -> None:
        self.service = service
        self.config = config
        self.mode = mode
        self.session = session
        self.turns: deque[tuple[str, set[str]]] = deque(maxlen=MAX_CALLS)
        self.ordinal = 0
        self.cache = HistoryTerms()

    def handle(self, data: bytes) -> dict[str, Any]:
        started = time.monotonic()
        require(0 < len(data) <= MAX_BYTES, "INVALID_REQUEST")
        scan(data)
        frame = Frame.model_validate_json(data)
        bound = self.service.bound
        require(frame.cwd == str(bound.repo), "PROJECT_NOT_BOUND")
        require(frame.retrieval == self.mode)
        # Check registration here and at delivery. read_detail and recall
        # both verify the actual workspace binding inside each service read.
        require(registration(self.config) == bound, "PROJECT_NOT_BOUND")
        if frame.command == "dsh-read":
            detail = DetailRequest.model_validate(frame.input)
            require(_address(detail) in dict(self.turns).get(frame.turn or "", set()))
            result = read_detail(self.service, detail, bound.repo)
            require(registration(self.config) == bound, "PROJECT_NOT_BOUND")
            return {"ok": True, "result": result}
        require(frame.turn is None, "INVALID_REQUEST")
        query = Recall.model_validate(frame.input)
        self.ordinal += 1
        result = recall(
            self.service,
            query,
            bound.repo,
            retrieval=self.mode,
            host_json=True,
            session=self.session,
            cache=self.cache,
        )
        require(registration(self.config) == bound, "PROJECT_NOT_BOUND")
        addresses = _addresses(result["memory"], query)
        result["retrieval"]["reader"] = {
            "ordinal": self.ordinal,
            "wall_ms": int(1000 * (time.monotonic() - started)),
            "keep_models": self.session.keep_models,
            **(
                {"gpu_idle_seconds": self.session.gpu_idle_seconds}
                if self.session.gpu_idle_seconds
                else {}
            ),
            "history_reused": self.cache.reused,
        }
        turn = secrets.token_hex(16)
        self.turns.append((turn, addresses))
        return {"ok": True, "result": result, "turn": turn}

    def reply(self, peer: socket.socket) -> bytes:
        try:
            credentials = peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            require(struct.unpack("3i", credentials)[1] == os.getuid())
            deadline = time.monotonic() + 5
            data = bytearray()
            while True:
                remaining = deadline - time.monotonic()
                require(remaining > 0, "INVALID_REQUEST")
                peer.settimeout(remaining)
                chunk = peer.recv(65536)
                if not chunk:
                    break
                data.extend(chunk)
                require(len(data) <= MAX_BYTES, "INVALID_REQUEST")
            response = canonical(self.handle(bytes(data)))
            require(len(response) <= MAX_BYTES, "INVALID_REQUEST")
            return response
        except CairnError as exc:
            error = exc
        except (ValueError, RecursionError):
            error = CairnError("INVALID_REQUEST")
        except Exception:
            # Per-request failures cannot surface project or driver diagnostics.
            error = CairnError("MEMORY_NOT_READY")
        return canonical({"ok": False, "error": error.public()})


@contextmanager
def listener(path: Path, repo: Path) -> Iterator[socket.socket]:
    require(path.is_absolute() and not safe_path(path).is_relative_to(repo))
    require(len(os.fsencode(path)) <= 107, "INVALID_REQUEST")
    parent = path.parent.stat()
    require(stat.S_ISDIR(parent.st_mode) and parent.st_uid == os.getuid())
    require(not parent.st_mode & 0o077 and not path.exists())
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(str(path))
        original = path.lstat()
        try:
            path.chmod(0o600)
            server.listen(1)
            server.settimeout(0.25)
            yield server
        finally:
            with suppress(FileNotFoundError):
                if os.path.samestat(path.lstat(), original):
                    path.unlink()


def serve(
    service: MemoryService,
    config: Path,
    path: Path,
    mode: str,
    idle: int,
    keep_models: bool,
    gpu_idle_seconds: int = 0,
) -> None:
    """The owner runs this foreground process explicitly and may terminate it."""
    require(Path.cwd() == service.bound.repo, "PROJECT_NOT_BOUND")
    require(
        1 <= idle <= 86400 and not ((keep_models or gpu_idle_seconds) and mode == "lexical"),
        "INVALID_REQUEST",
    )
    stopping = False

    def stop(*_: object) -> None:
        nonlocal stopping
        stopping = True

    with (
        listener(path, service.bound.repo) as server,
        closing(
            WorkerSession(
                measure=True, keep_models=keep_models, gpu_idle_seconds=gpu_idle_seconds
            )
        ) as worker,
    ):
        reader = Reader(service, config, mode, worker)
        signals = {sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM)}
        try:
            last = time.monotonic()
            while not stopping and time.monotonic() - last < idle:
                try:
                    conn, _ = server.accept()
                except TimeoutError:
                    continue
                with conn, suppress(OSError):
                    response = reader.reply(conn)
                    try:
                        conn.settimeout(5)
                        conn.sendall(response)
                    finally:
                        del response
                last = time.monotonic()
        finally:
            for sig, handler in signals.items():
                signal.signal(sig, handler)
