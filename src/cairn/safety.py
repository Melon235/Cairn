"""Common validation for service-owned paths, canonical JSON and secret scanning."""

import hashlib
import json
import os
import re
import tempfile
import unicodedata
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import BaseModel

from .errors import CairnError, require

ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,95}$"
COMMIT_PATTERN = r"^[a-f0-9]{40}$"
DIGEST_PATTERN = r"^[a-f0-9]{64}$"
MAX_FILE = 2 * 1024 * 1024

_SENSITIVE = re.compile(
    r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----|"
    r"(?:AKIA|ASIA)[A-Z0-9]{16}|(?:github_pat_|gh[pousr]_|sk-)[a-z0-9_-]{16,}|"
    r"(?:postgres(?:ql)?|https?|redis)://[^\s:/]+:[^\s@]+@|"
    r"\bbearer\s+[a-z0-9._~+/=-]{8,}|"
    r"""\b(?:api[_-]?key|access[_-]?token|password|passwd|secret|client[_-]?secret)"""
    r"""["']?\s*[:=]\s*["']?[^\s"'\]}]{4,}""",
    re.IGNORECASE,
)


def scan(data: bytes) -> None:
    require(len(data) <= MAX_FILE, "INVALID_REQUEST")
    text = data.decode("utf-8", errors="strict")
    if _SENSITIVE.search(text):
        raise CairnError("SECRET_DETECTED")
    header = (
        text.removeprefix("---\n").partition("\n---\n")[0] if text.startswith("---\n") else text
    )
    try:
        stack = [json.loads(header)]
    except json.JSONDecodeError:
        return
    while stack:
        value = stack.pop()
        if isinstance(value, dict):
            stack.extend(value.values())
        elif isinstance(value, list):
            stack.extend(value)
        elif isinstance(value, str) and _SENSITIVE.search(value):
            raise CairnError("SECRET_DETECTED")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalized(text: str) -> str:
    return unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))


def canonical(value: Any) -> bytes:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def digest(value: Any) -> str:
    return sha(canonical(value))


def checked_id(value: str) -> str:
    require(re.fullmatch(ID_PATTERN, value))
    return value


def relative(value: str, *, glob: bool = False) -> str:
    path = PurePosixPath(value)
    if (
        not value
        or value != path.as_posix()
        or not path.parts
        or path.is_absolute()
        or any(part.lower() in {"..", ".git"} for part in path.parts)
        or any(c in value for c in "\\:\x00")
        or any(ord(c) < 32 for c in value)
        or not glob
        and any(c in value for c in "*?[]")
        or value != normalized(value)
        or len(value) > 1024
    ):
        raise ValueError("expected a canonical relative path")
    return value


def safe_path(path: Path) -> Path:
    """Require existing and missing components to be symlink free."""
    absolute = path.absolute()
    require(absolute.anchor == "/" and ".." not in absolute.parts)
    for part in (absolute, *absolute.parents):
        require(not part.is_symlink())
    return absolute


def private_dir(path: Path) -> Path:
    path = safe_path(path)
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    require(path.is_dir() and path.stat().st_uid == os.getuid())
    require(path.stat().st_mode & 0o022 == 0)
    return path


def atomic_write(path: Path, data: bytes, *, create: bool = False) -> None:
    path = safe_path(path)
    private_dir(path.parent)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            if create:
                os.link(tmp, path)
            else:
                os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
