"""Real Unix transport and CLI with no database, no dsh or model needed."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

from cairn.binding import bind
from cairn.dsh_reader import listener
from cairn.errors import CairnError
from cairn.safety import canonical


@contextmanager
def running(repo, config, mode, env, *, keep=False, idle=90, gpu=0):
    with tempfile.TemporaryDirectory(prefix="cairn-ipc-", dir="/tmp") as folder:
        address = Path(folder) / "reader.sock"
        command = [
            Path(sys.executable).with_name("cairn"),
            "--config",
            config,
            "dsh-reader",
            "--retrieval",
            mode,
            "--socket",
            address,
            "--idle-seconds",
            str(idle),
        ]
        if keep:
            command.append("--keep-models")
        if gpu:
            command.extend(["--gpu-idle-seconds", str(gpu)])
        with subprocess.Popen(
            command,
            env=env,
            cwd=repo,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as child:
            try:
                deadline = time.monotonic() + 10
                while not address.is_socket() or address.stat().st_mode & 0o777 != 0o600:
                    assert child.poll() is None and time.monotonic() < deadline
                    time.sleep(0.02)
                yield address, child
            finally:
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=12)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
                        raise
        assert child.returncode == 0 and not address.exists()


def query(address, raw):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(230)
        client.connect(str(address))
        client.sendall(raw)
        client.shutdown(socket.SHUT_WR)
        with client.makefile("rb") as response:
            return json.load(response)


def test_refuse_invalid_client_frames_then_idle_exit(repo, tmp_path):
    config = tmp_path / "cfg"
    bind(config, tmp_path / "home", repo, "shop", "dev")
    data = dict(
        protocol=1,
        retrieval="lexical",
        cwd=str(repo),
        command="dsh-recall",
        input=dict(task="unique private query", details=True),
    )
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path)}
    with running(repo, config, "lexical", env, idle=2) as (address, process):
        for payload, code in [
            (b"{", "INVALID_REQUEST"),
            (canonical({**data, "cwd": "/wrong"}), "PROJECT_NOT_BOUND"),
            (canonical({**data, "retrieval": "auto"}), "SCOPE_DENIED"),
            (canonical({**data, "command": "capture"}), "INVALID_REQUEST"),
            (canonical(data), "MEMORY_NOT_READY"),  # intentionally no database
        ]:
            response = query(address, payload)
            assert not response["ok"] and response["error"]["error_code"] == code
            assert b"unique private query" not in canonical(response)
        assert process.wait(timeout=6) == 0


def test_socket_is_private_and_never_overwrites_an_existing_file(repo):
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        address = Path(folder) / "reader.sock"
        for mode in (0o755, 0o770):
            address.parent.chmod(mode)
            with pytest.raises(CairnError), listener(address, repo):
                pytest.fail("public directory")
        address.parent.chmod(0o700)
        address.write_text("owner data")
        with pytest.raises(CairnError), listener(address, repo):
            pytest.fail("file exists")
        assert address.read_text() == "owner data"
        link = address.parent / "link"
        link.symlink_to(address)
        with pytest.raises(CairnError), listener(link, repo):
            pytest.fail("symlink")
        with pytest.raises(CairnError), listener(repo / "sock", repo):
            pytest.fail("in checkout")
        fresh = address.parent / "new"
        with listener(fresh, repo):
            assert fresh.is_socket() and fresh.stat().st_mode & 0o777 == 0o600
            fresh.unlink()
            fresh.write_text("replacement")
        assert fresh.read_text() == "replacement"
