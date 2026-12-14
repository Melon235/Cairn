"""Git subprocess boundary for SHA-1 repositories. Never invoke a shell."""

import os
import re
import subprocess
from pathlib import Path

from .errors import CairnError, require
from .safety import COMMIT_PATTERN, safe_path


def check_oid(oid: str) -> str:
    require(re.fullmatch(COMMIT_PATTERN, oid), "VERSION_UNRESOLVED")
    return oid


def git(
    root: Path,
    *args: str,
    data: bytes = b"",
    index: Path | None = None,
    error: str = "MEMORY_NOT_READY",
    timeout: int = 45,
) -> bytes:
    env = {
        "PATH": os.environ["PATH"],
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_CEILING_DIRECTORIES": str(root.parent),
        "GIT_AUTHOR_NAME": "Cairn",
        "GIT_AUTHOR_EMAIL": "service@cairn.invalid",
        "GIT_COMMITTER_NAME": "Cairn",
        "GIT_COMMITTER_EMAIL": "service@cairn.invalid",
    }
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    try:
        run = subprocess.run(
            [
                "git",
                "--no-pager",
                "--literal-pathspecs",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "protocol.allow=never",
                *args,
            ],
            input=data,
            cwd=safe_path(root),
            env=env,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise CairnError(error) from None
    require(run.returncode == 0, error)
    return run.stdout


def require_commit(root: Path, oid: str) -> None:
    require(
        git(root, "cat-file", "-t", check_oid(oid), error="VERSION_UNRESOLVED") == b"commit\n",
        "VERSION_UNRESOLVED",
    )


def commit(root: Path, ref: str = "HEAD") -> str:
    return check_oid(
        git(root, "rev-parse", "--verify", ref + "^{commit}", error="VERSION_UNRESOLVED")
        .decode()
        .strip()
    )


def ancestor(root: Path, base: str, tip: str) -> None:
    git(
        root,
        "merge-base",
        "--is-ancestor",
        check_oid(base),
        check_oid(tip),
        error="REBASE_REQUIRED",
    )
