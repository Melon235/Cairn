"""Build deterministic Python zipapps from sealed bytes. Run only in a fresh sandbox."""

import io
import json
import os
import re
import signal
import subprocess
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .errors import require
from .probes import sandbox_prefix
from .safety import MAX_FILE, canonical, scan

WORKER = Path(__file__).with_name("_artifact_worker.py").resolve()
MAX_MEMBERS = 4096
MAX_SOURCE = 32 * 1024 * 1024
MAX_ARCHIVE = MAX_SOURCE + 2 * 1024 * 1024


def package(files: dict[str, bytes]) -> bytes:
    """Do not import, compile, install dependencies or run build hooks in the host."""
    require("__main__.py" in files and len(files) <= MAX_MEMBERS)
    require(sum(map(len, files.values())) <= MAX_SOURCE)
    stream = io.BytesIO()
    with ZipFile(stream, "w") as output:
        for name, data in sorted(files.items()):
            require(
                len(name) <= 240
                and re.fullmatch(r"(?:[a-zA-Z_]\w*/)*[a-zA-Z_]\w*\.py", name, re.ASCII)
            )
            scan(data)
            info = ZipInfo(name)
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            output.writestr(info, data)
    require(stream.tell() <= MAX_ARCHIVE)
    return stream.getvalue()


def _distinct(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError
    return value


def decode(raw: bytes, count: int) -> list[dict[str, Any]]:
    """Require one complete JSON object per input. Python bool and int are distinct."""
    require(0 < len(raw) <= MAX_FILE and raw.endswith(b"\n"), "SOURCE_UNVERIFIED")
    rows = raw[:-1].split(b"\n")
    require(len(rows) == count, "SOURCE_UNVERIFIED")
    values = [json.loads(row.decode(), object_pairs_hook=_distinct) for row in rows]
    require(all(isinstance(v, dict) for v in values), "SOURCE_UNVERIFIED")
    canonical(values)  # reject non-finite numbers
    return values


def run_artifact(
    box: Path,
    current: bytes,
    batches: list[tuple[str, list[dict[str, Any]]]],
    *,
    previous: bytes | None = None,
    timeout: float = 15,
) -> list[dict[str, Any]]:
    """Only a fixed program, two read-only artifacts at most, and bounded JSON input."""
    require(0 < timeout <= 60 and 0 < len(batches) <= 32)
    bundles = {"current": current}
    if previous is not None:
        bundles["previous"] = previous
    require(all(name in bundles and rows for name, rows in batches))
    count = sum(len(rows) for _, rows in batches)
    require(count <= 16384)
    payload = canonical(
        [(name, "".join(canonical(r).decode() + "\n" for r in rows)) for name, rows in batches]
    )
    require(len(payload) <= MAX_FILE)
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="cairn-artifact-") as directory:
        for name, blob in bundles.items():
            require(0 < len(blob) <= MAX_ARCHIVE)
            (Path(directory) / (name + ".pyz")).write_bytes(blob)
        args = [
            *sandbox_prefix(box),
            "--ro-bind",
            str(WORKER),
            "/worker.py",
            "--ro-bind",
            directory,
            "/release",
            "--dev",
            "/dev",
            "--size",
            "67108864",
            "--tmpfs",
            "/tmp",
            "--chdir",
            "/tmp",
            "--remount-ro",
            "/",
            "/runtime/bin/python3.11",
            "-ISB",
            "/worker.py",
        ]
        with tempfile.TemporaryFile(dir="/tmp") as out:
            process = subprocess.Popen(
                args,
                stdin=subprocess.PIPE,
                stdout=out,
                stderr=subprocess.DEVNULL,
                env={},
                cwd="/tmp",
                close_fds=True,
                start_new_session=True,
            )
            try:
                process.communicate(payload, timeout=timeout)
            except BaseException as error:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
                if isinstance(error, subprocess.TimeoutExpired):
                    raise TimeoutError from None
                raise
            require(process.returncode == 0, "SOURCE_UNVERIFIED")
            out.seek(0)
            return decode(out.read(MAX_FILE + 1), count)
