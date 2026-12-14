"""Narrow local process boundary for the pinned, independently installed dependency."""

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from psycopg.conninfo import conninfo_to_dict

from .errors import CairnError, require
from .git import commit, git
from .safety import canonical, digest, safe_path

ATLAS_COMMIT = "328aaafae4c7c4b0afb0b60271bdd6957a2d5481"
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
        return digest([ATLAS_COMMIT, pg.port or 5432, pg.path, uri, collection])
    except (ValueError, TypeError) as exc:
        raise CairnError("INDEX_UNAVAILABLE") from exc


def invoke(payload: dict[str, Any]) -> dict[str, Any]:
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
    try:
        process = subprocess.run(
            [python, "-I", "-B", Path(__file__).with_name("atlas_worker.py")],
            input=canonical(payload),
            capture_output=True,
            timeout=900 if payload["action"] == "build" else 180,
            cwd=root,
            env=env,
            check=False,
        )
        # Child diagnostics can contain queries, documents and connection details.
        require(
            process.returncode == 0 and len(process.stdout) <= 16 * 1024 * 1024,
            "INDEX_UNAVAILABLE",
        )
        result = json.loads(process.stdout)
        require(isinstance(result, dict), "INDEX_UNAVAILABLE")
        return dict(result)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        raise CairnError("INDEX_UNAVAILABLE", retryable=True) from None
