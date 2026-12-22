"""Narrow local process boundary for the pinned, independently installed dependency."""

import json
import os
import re
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from psycopg.conninfo import conninfo_to_dict

from .atlas_session import MAX_REPLY, WorkerSession
from .errors import CairnError, require
from .git import commit, git
from .rerank import MODEL, Gateway
from .safety import canonical, digest, safe_path

ATLAS_COMMIT = "4ab49bd38b2c30f9d25e9f8c9b3dea4eb396f3e4"
# Stable publication namespace of the original, unchanged Part I implementation.
BUILD_BASE = "328aaafae4c7c4b0afb0b60271bdd6957a2d5481"
# Frozen Part I identity. Never admit a publication with different build semantics.
PIPELINE = "91562c1705cc9f7cac47cf8447422afccc225bf2904aff3bb490d5c356c853f1"
VARIABLES = (
    "CAIRN_ATLAS_PYTHON",
    "CAIRN_ATLAS_ROOT",
    "CAIRN_ATLAS_DSN",
    "CAIRN_MILVUS_URI",
    "CAIRN_MILVUS_COLLECTION",
)


def configured() -> bool:
    return all(os.environ.get(key) for key in VARIABLES)


def backend() -> str:
    """Stable, credential-free backend identity. These are service settings only."""
    require(configured(), "INDEX_UNAVAILABLE")
    try:
        dsn = os.environ["CAIRN_ATLAS_DSN"]
        pg = urlsplit(dsn)
        params = conninfo_to_dict(dsn)
        uri = os.environ["CAIRN_MILVUS_URI"]
        mv = urlsplit(uri)
        collection = os.environ["CAIRN_MILVUS_COLLECTION"]
        require(
            pg.scheme == "postgresql"
            and pg.username
            and pg.hostname == "127.0.0.1"
            and not pg.query
            and not pg.fragment
            and set(params) <= {"user", "password", "host", "port", "dbname"}
            and params.get("host") == "127.0.0.1"
            and re.fullmatch(r"/cairn_atlas_[a-z0-9_]{1,45}", pg.path)
            and re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}", uri)
            and mv.port
            and re.fullmatch(r"cairn_[a-z0-9_]{1,55}", collection),
            "INDEX_UNAVAILABLE",
        )
        return digest([BUILD_BASE, pg.port or 5432, pg.path, uri, collection])
    except (ValueError, TypeError) as exc:
        raise CairnError("INDEX_UNAVAILABLE") from exc


def _timeout(payload: dict[str, Any]) -> int:
    """Only builds scale with publication size. The pinned runner writes one document at a time."""
    if payload["action"] != "build":
        return 180
    # Up to three per-collection flush barriers per changed document. The stock
    # local service allows one every ten seconds. Reused entries only read back.
    changed = len(payload.get("manifest", {}))
    retained = len(payload.get("reuse", {}))
    return min(12 * 3600, max(900, 120 + 40 * changed + retained))


def invoke(
    payload: dict[str, Any],
    *,
    gateway: Gateway | None = None,
    session: WorkerSession | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    backend()
    root = safe_path(Path(os.environ["CAIRN_ATLAS_ROOT"]))
    python = Path(os.environ["CAIRN_ATLAS_PYTHON"])
    require(
        python.is_absolute() and python.is_file() and commit(root) == ATLAS_COMMIT,
        "INDEX_UNAVAILABLE",
    )
    require(
        not git(root, "status", "--porcelain", "--untracked-files=all", "--", "src"),
        "INDEX_UNAVAILABLE",
    )
    env = {
        k: os.environ[k]
        for k in (*VARIABLES, "PATH", "HOME", "HF_HOME", "CUDA_VISIBLE_DEVICES")
        if k in os.environ
    }
    env.update(
        HF_HUB_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TRANSFORMERS_OFFLINE="1",
        TOKENIZERS_PARALLELISM="false",
        OMP_NUM_THREADS="2",
        MKL_NUM_THREADS="2",
        GRPC_ENABLE_FORK_SUPPORT="0",
        DO_NOT_TRACK="1",
        LANG="C.UTF-8",
    )

    command = [str(python), "-I", "-B", str(Path(__file__).with_name("atlas_worker.py"))]
    if payload["action"] == "retrieve" and (
        os.getenv("CAIRN_ATLAS_TIMINGS") == "1" or (session and session.measure)
    ):
        payload = dict(payload, measure=True)
    if session and session.keep_models:
        require(gateway is None and payload["action"] == "retrieve", "INDEX_UNAVAILABLE")
        payload = dict(payload, keep_models=True)

    def execute(data: dict[str, Any], fds: tuple[int, ...] = ()) -> dict[str, Any]:
        if session is not None:
            require(data["action"] == "retrieve", "INDEX_UNAVAILABLE")
            return session.request(command, root, env, canonical(data), fds)
        process = subprocess.run(
            command,
            input=canonical(data),
            pass_fds=fds,
            capture_output=True,
            timeout=_timeout(payload),
            cwd=root,
            env=env,
            check=False,
        )
        # Child diagnostics can contain queries, documents and connection details.
        require(
            process.returncode == 0 and len(process.stdout) <= MAX_REPLY,
            "INDEX_UNAVAILABLE",
        )
        result = json.loads(process.stdout)
        require(isinstance(result, dict), "INDEX_UNAVAILABLE")
        return dict(result)

    def finish(result: dict[str, Any]) -> dict[str, Any]:
        if payload.get("measure"):
            timings = result.get("retrieval_timings")
            if not isinstance(timings, dict):
                raise CairnError("INDEX_UNAVAILABLE")
            require(
                timings.get("gpu_resident", False)
                is bool(session and session.gpu_idle_seconds),
                "INDEX_UNAVAILABLE",
            )
            timings["total_ms"] = int((time.monotonic() - started) * 1000)
        return result

    try:
        if gateway is None:
            return finish(execute(payload))
        require(payload["action"] == "retrieve", "INDEX_UNAVAILABLE")
        attempts, timeout = gateway.limits
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with parent, ThreadPoolExecutor(max_workers=1) as executor, child:
            parent.settimeout(180)
            future = executor.submit(gateway.serve, parent)
            fd = child.fileno()
            spec = {
                "fd": fd,
                "model": MODEL,
                "max_attempts": attempts,
                "timeout": timeout,
            }
            result = execute(dict(payload, rerank=spec), (fd,))
            child.close()
            future.result()
            trace = result.get("rerank_trace")
            if not isinstance(trace, dict):
                raise CairnError("INDEX_UNAVAILABLE")
            trace.update(gateway.totals())
            return finish(result)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        raise CairnError("INDEX_UNAVAILABLE", retryable=True) from None
