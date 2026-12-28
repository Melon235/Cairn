"""Small common I/O surface for public commitments and non-production exercises."""

import hashlib
import json
import os
import re
import socket
import stat
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = Path("/workspace/cairn-progress/P21")
HASH = re.compile("[0-9a-f]{64}")
ZERO = "0" * 64
IDENTIFIER = re.compile("[a-z][a-z0-9]{2,23}")


class Stop(ValueError):
    """Static public error codes only. Do not include task bodies or tool output."""


def need(condition, why="INCONSISTENT"):
    if not condition:
        raise Stop(why)


def exact(actual, expected, why="DRIFT"):
    need(raw(actual) == raw(expected), why)


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def raw(obj):
    return json.dumps(
        obj, allow_nan=False, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()


def digest(obj):
    return sha(raw(obj))


def unique(items):
    result = dict(items)
    need(len(result) == len(items), "DUPLICATE")
    return result


def decode(blob):
    def reject(_):
        raise Stop("BAD_NUMBER")

    need(isinstance(blob, bytes) and len(blob) <= 8 * 1024 * 1024, "SIZE")
    return json.loads(blob.decode(), object_pairs_hook=unique, parse_constant=reject)


def directory(folder):
    info = folder.lstat()
    need(
        folder.is_absolute()
        and folder.resolve(strict=True) == folder
        and stat.S_ISDIR(info.st_mode)
        and not info.st_mode & 0o077
        and info.st_uid == os.geteuid(),
        "DIRECTORY",
    )


def file(path, *, private=False, limit=8 * 1024 * 1024):
    p = path.lstat()
    need(
        path.resolve(strict=True) == path
        and stat.S_ISREG(p.st_mode)
        and p.st_nlink == 1
        and p.st_size <= limit,
        "FILE",
    )
    if private:
        need(not p.st_mode & 0o077 and p.st_uid == os.geteuid(), "OWNER")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        actual = os.fstat(stream.fileno())
        need(os.path.samestat(p, actual), "REPLACED")
        data = stream.read(limit + 1)
    need(len(data) == p.st_size, "LENGTH")
    return data


def load(path, **kwargs):
    return decode(file(path, **kwargs))


def sync(folder):
    fd = os.open(folder, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def put(path, data):
    """Single assignment. A partial file is an error, never an implicit retry."""
    directory(path.parent)
    with path.open("xb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    sync(path.parent)
    need(file(path, private=True, limit=len(data)) == data, "WRITE")


def save(path, data):
    put(path, raw(data))


def disconnected(*, supervisor=False):
    need(
        __debug__
        and sys.version_info[:3] == (3, 11, 16)
        and os.geteuid() != 0
        and {s for _, s in socket.if_nameindex()} == {"lo"}
        and not {
            "DEEPSEEK_API_KEY",
            "OPENAI_API_KEY",
            "DEEPSEEK_BASE_URL",
            "GITHUB_ACTIONS",
            "CAIRN_DSN",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "NODE_OPTIONS",
        }
        & os.environ.keys()
        and all(not Path(p).exists() for p in ["/workspace/.cairn-p15-private", "/root/.ssh"])
        and (supervisor or not Path("/run/docker.sock").exists()),
        "ISOLATION",
    )


def isolated_main(callback):
    os.umask(0o077)
    try:
        callback()
    except Exception as exc:
        reason = (
            str(exc)
            if isinstance(exc, Stop) and re.fullmatch(r"[A-Z0-9_]{1,50}", str(exc))
            else type(exc).__name__
        )
        trace = exc.__traceback__
        frames = []
        while trace:
            path = Path(trace.tb_frame.f_code.co_filename)
            if path.parent == HERE:
                frames.append(f"{path.stem}-{trace.tb_lineno}")
            trace = trace.tb_next
        print("STOP", reason, *frames[-6:], flush=True)
        raise SystemExit(1) from None
