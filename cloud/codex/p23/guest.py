"""Runs inside an empty namespace. No project history, tests, labels or worktrees."""

import hashlib
import importlib.metadata
import json
import os
import re
import runpy
import socket
import sys
from pathlib import Path


def inventory(engine, name, version):
    must, emit = engine["must"], engine["emit"]
    dist = importlib.metadata.distribution("offline-" + name)
    must(dist.version == version)
    scripts = {}
    for item in dist.entry_points:
        must(item.group == "console_scripts" and item.name not in scripts)
        scripts[item.name] = item.value
        must((engine["BIN"] / item.name).is_file())
    files = {}
    for p in dist.files:
        if p.suffix == ".py":
            real = Path(p.locate())
            must(real.resolve(strict=True).is_relative_to(sys.prefix))
            files[str(p)] = hashlib.sha256(real.read_bytes()).hexdigest()
    emit(dict(files=files, scripts=scripts))


def main():
    os.umask(0o077)
    engine = runpy.run_path("/engine.py")
    must, emit, uv = engine["must"], engine["emit"], engine["uv"]
    run, folder = engine["run"], engine["BIN"]
    role, name, version = sys.argv[1:]
    must(sys.version_info[:3] == (3, 11, 16) and __debug__ and os.geteuid() != 0)
    must({s for _, s in socket.if_nameindex()} == {"lo"})
    must(
        not any(
            Path("/" + p).exists()
            for p in (
                "workspace",
                "inputs",
                "input",
                "run/docker.sock",
                "judge",
                "tests",
                "out",
                "source",
                "vault",
                "packets",
                "private",
                "ipc",
                "builders",
                "feedback",
                "client",
            )
        )
    )
    must(not {"HTTP_PROXY", "HTTPS_PROXY", "CAIRN_DSN", "DEEPSEEK_API_KEY"} & os.environ.keys())
    if role == "inventory":
        inventory(engine, name, version)
        return
    must(role == "invoke" and not list(Path("/wheels").iterdir()))
    os.environ.update(
        UV_PYTHON_DOWNLOADS="never",
        UV_LINK_MODE="copy",
        SOURCE_DATE_EPOCH="1700000000",
        PYTHONDONTWRITEBYTECODE="1",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        PATH=f"{folder}:/usr/bin:/bin",
        RAYON_NUM_THREADS="2",
        TZ="UTC",
        LC_ALL="C.UTF-8",
    )
    must(uv("--version").split()[:2] == [b"uv", b"0.12.8"])
    uv("venv", "--quiet", "--python", engine["PY"], folder.parent)
    (wheel,) = Path("/app").glob("*.whl")
    engine["install"](wheel)
    installed = json.loads(
        run([folder / "python", "-IB", "/job.py", "inventory", name, version]).stdout
    )
    emit(installed)
    for line in sys.stdin.buffer:
        must(len(line) < 32768)
        obj = json.loads(line)
        command = obj["command"]
        must(command in installed["scripts"] and re.fullmatch("[a-z][a-z0-9]{2,23}", command))
        state = Path("/data/db")
        must(not state.is_symlink())
        before = state.read_bytes() if state.exists() else b""
        proc = run(
            [folder / command, state],
            payload=json.dumps(obj["request"]).encode(),
            codes=(0, 2, 64),
            timeout=8,
        )
        must(len(proc.stdout) < 16384 and not proc.stderr)
        must(not state.is_symlink() and all(p == state for p in state.parent.iterdir()))
        after = state.read_bytes() if state.exists() else b""
        must(len(after) < 32768)
        emit(dict(exit=proc.returncode, output=proc.stdout.decode(), changed=before != after))


if __name__ == "__main__":
    main()
