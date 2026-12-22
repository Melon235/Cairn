"""Run as a separate pytest file in a trusted AtlasRAG tests/stage11 export."""

import asyncio
import fcntl
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from atlasrag.runtime import ownership
from atlasrag.server import launcher
from atlasrag.server.config import ServerConfig
from stage11.test_launcher_lifecycle import (
    _make_runtime_with_timeout,
    _start_locked_coordinator,
    _unused_loopback_port,
    _wait_for_discovery,
)

# A fresh OS process, with no inherited lock fd or access to the launcher's objects.
PROBE = """
import fcntl, sys
with open(sys.argv[1], 'rb') as f:
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(3)
"""


def available(path):
    code = subprocess.run([sys.executable, "-I", "-c", PROBE, path], timeout=3).returncode
    assert code in (0, 3)
    return code == 0


@pytest.mark.parametrize(
    ("fault", "outcome"),
    [
        ("clean", "CONFIRMED_RELEASED"),
        ("unlock", "FAILED_AFTER_RELEASE"),
        ("close", "FAILED_AFTER_RELEASE"),
        ("both", "FAILED_AFTER_RELEASE"),
        ("unknown", "FAILED_UNKNOWN"),
        ("duplicate", "FAILED_LOCK_RETAINED"),
        ("publication", "CONFIRMED_RELEASED"),
    ],
)
@pytest.mark.asyncio
async def test_real_handoff(tmp_path, monkeypatch, fault, outcome):
    state = tmp_path / "state"
    path = tmp_path / "owner" / "runtime.lock"
    monkeypatch.setattr(ownership, "canonical_lock_path", lambda: path)
    owners = []

    async def start(config, bus, settled):
        return await _start_locked_coordinator(config, bus, settled, harness_sink=owners)

    server = launcher.ServerLauncher(
        runtime_config=_make_runtime_with_timeout(1.0),
        server_config=ServerConfig(
            host="127.0.0.1", port=_unused_loopback_port(), state_directory=str(state)
        ),
        coordinator_factory=start,
    )
    serving = asyncio.create_task(server.serve())
    await _wait_for_discovery(state, serving)
    lock = owners[0].ownership
    assert not available(path)
    (original,) = (int(p.name) for p in Path("/proc/self/fd").iterdir() if p.resolve() == path)
    duplicate = os.dup(original) if fault == "duplicate" else None
    write, unlock, close = launcher.write_secure_local_file, fcntl.flock, os.close
    replacements = []
    events = []
    shared_cleared = []
    free_at_publication = []

    def on_flock(fd, flags):
        if fd == original and flags == fcntl.LOCK_UN:
            events.append("unlock")
            shared_cleared.append(
                not any((state / name).exists() for name in ("control.token", "server.json"))
                and not list(state.glob("shutdown-*.json"))
            )
            if fault in ("unlock", "both", "duplicate"):
                raise OSError("injected unlock")
        return unlock(fd, flags)

    def on_close(fd):
        if fd != original:
            return close(fd)
        events.append("close")
        close(fd)
        # Pin the freed number to a different file. Detect any retry on this number.
        other = os.open(os.devnull, os.O_RDONLY)
        if other != fd:
            os.dup2(other, fd)
            close(other)
        replacements.append(fd)
        if fault in ("close", "both"):
            raise OSError("injected failure after kernel close")

    def on_write(*args, **kwargs):
        # Older implementations add their own directory-creation options.
        dst = args[0] if args else kwargs["path"]
        if dst.name.startswith("shutdown-"):
            events.append("publish")
            free_at_publication.append(available(path))
            if fault == "publication":
                raise OSError("injected publication")
        return write(*args, **kwargs)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(fcntl, "flock", on_flock)
            patch.setattr(os, "close", on_close)
            patch.setattr(launcher, "write_secure_local_file", on_write)
            if fault == "unknown":
                inspect = lock.inspect_kernel_ownership
                patch.setattr(
                    lock,
                    "inspect_kernel_ownership",
                    lambda: ownership.LockOwnershipState.UNKNOWN if replacements else inspect(),
                )
            server.uvicorn_server.handle_exit(signal.SIGTERM, None)
            code = await asyncio.wait_for(serving, timeout=6)
            free = available(path)
            receipts = list(state.glob("shutdown-*.json"))
            observed = str(getattr(lock, "release_outcome", "MISSING"))
            print(
                json.dumps(
                    dict(
                        fault=fault,
                        exit=code,
                        available=free,
                        events=events,
                        outcome=observed,
                        receipts=len(receipts),
                    )
                )
            )
            assert code == (0 if fault == "clean" else 4)
            assert free == (fault != "duplicate")
            if fault == "clean":
                (receipt,) = receipts
                assert receipt.name == f"shutdown-{server.server_instance_id}.json"
                payload = json.loads(receipt.read_bytes())
                assert type(payload["pid"]) is int and payload["pid"] == os.getpid()
                assert payload["status"] == "CLEAN_SHUTDOWN"
            else:
                assert not receipts and server.shutdown_receipt is None
            assert not list(state.glob("*.tmp"))
            assert (
                not (state / "control.token").exists() and not (state / "server.json").exists()
            )
            assert observed == outcome
            expected = ["unlock", "close"]
            if fault in ("clean", "publication"):
                expected.append("publish")
            assert shared_cleared == [True]
            assert free_at_publication == ([True] if "publish" in expected else [])
            assert events == expected
            lock.release()
            assert events == expected
            assert os.path.samefile(f"/proc/self/fd/{original}", os.devnull)
    finally:
        if duplicate is not None:
            close(duplicate)
        for fd in set(replacements):
            close(fd)
        if lock.acquired:
            lock.release()
    assert available(path)
