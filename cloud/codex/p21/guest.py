"""Unprivileged build/install child. It never receives expected answers."""

import importlib.metadata
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

TMP = Path("/tmp")
BIN = TMP / "venv/bin"
PY = "/runtime/bin/python3.11"


def must(ok):
    if not ok:
        raise ValueError("Isolated package check")


def run(args, *, cwd=TMP, payload=None, codes=(0,), timeout=100):
    p = subprocess.run(
        args, cwd=cwd, input=payload or b"", capture_output=True, timeout=timeout
    )
    if p.returncode not in codes and args[0] == "/uv":
        labels = [
            k.upper()
            for k in (
                "permission",
                "read-only",
                "build",
                "requires",
                "missing",
                "not found",
                "download",
                "wheel",
                "offline",
                "invalid",
                "pyproject",
            )
            if k.encode() in p.stderr.lower()
        ]
        if args[4] in ("build", "venv", "pip"):
            print(
                "OP",
                args[4],
                p.returncode,
                "_".join(labels).replace("-", "_").replace(" ", "_") or "ERROR",
                file=sys.stderr,
            )
    must(p.returncode in codes)
    return p


def uv(*args, cwd=TMP):
    return run(["/uv", "--no-config", "--offline", "--no-cache", *args], cwd=cwd).stdout


def install(*wheels):
    if wheels:
        uv(
            "pip",
            "install",
            "--quiet",
            "--no-index",
            "--no-deps",
            "--no-build",
            "--python",
            BIN / "python",
            *wheels,
        )


def emit(obj):
    print(json.dumps(obj, allow_nan=False, sort_keys=True, separators=(",", ":")), flush=True)


def upstream(names):
    cwd = TMP / "project"
    shutil.copytree("/tests", cwd)
    cmd = [
        BIN / "python",
        "-B",
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "--tb=no",
        "--disable-warnings",
        "--strict-config",
        *names,
    ]
    p = run(cmd, cwd=cwd, codes=(0, 1, 2, 3, 4, 5), timeout=240)
    stats = {
        name.decode(): int(n)
        for n, name in re.findall(
            rb"([0-9]+) (passed|failed|skipped|xfailed|xpassed|errors?|deselected)\b", p.stdout
        )
    }
    emit(dict(exit=p.returncode, stats=stats))


def build():
    src = TMP / "source"
    shutil.copytree("/source", src)
    uv(
        "build",
        "--quiet",
        "--no-build-isolation",
        "--wheel",
        "--python",
        BIN / "python",
        "--out-dir",
        TMP / "output",
        cwd=src,
    )
    (wheel,) = (TMP / "output").glob("*.whl")
    must(
        all(
            p == wheel or (p.name == ".gitignore" and p.is_file() and not p.is_symlink())
            for p in wheel.parent.iterdir()
        )
    )
    must(wheel.is_file() and wheel.suffix == ".whl" and not wheel.is_symlink())
    shutil.copyfile(wheel, Path("/out") / wheel.name)
    emit({"built": True})


def inventory(code, version):
    meta = importlib.metadata.distribution("cairn-lab-" + code)
    must(meta.version == version)
    module = __import__(code)
    path = Path(module.__file__)
    must(path.resolve().is_relative_to(sys.prefix) and path.name == code + ".py")
    (script,) = list(meta.entry_points)
    must((script.name, script.value, script.group) == (code, code + ":main", "console_scripts"))
    import hashlib

    emit({"installed": hashlib.sha256(path.read_bytes()).hexdigest()})


def application(name, version):
    must(not any(Path(p).exists() for p in ["/source", "/judge", "/tests", "/out"]))
    (wheel,) = Path("/app").glob("*.whl")
    install(wheel)
    location = run([BIN / "python", "-IB", "/job.py", "installed", name, version])
    emit(json.loads(location.stdout))
    # /data is the only shared state. No cases, future versions or feedback in this mount.
    for line in sys.stdin.buffer:
        must(len(line) < 32768)
        obj = json.loads(line)
        lane = obj["lane"]
        must(lane in {"example", "hidden", "test"})
        state = Path("/data") / lane
        must(not state.is_symlink())
        before = state.read_bytes() if state.exists() else b""
        p = run(
            [BIN / name, state],
            payload=json.dumps(obj["request"]).encode(),
            codes=(0, 2, 64),
            timeout=8,
        )
        must(len(p.stdout) < 32768 and not p.stderr)
        must(not state.is_symlink())
        after = state.read_bytes() if state.exists() else b""
        must(len(after) < 32768)
        emit({"exit": p.returncode, "output": p.stdout.decode(), "unchanged": before == after})


def main():
    os.umask(0o077)
    role, *args = sys.argv[1:]
    must(sys.version_info[:3] == (3, 11, 16) and __debug__ and os.geteuid() != 0)
    must({s for _, s in socket.if_nameindex()} == {"lo"})
    must(
        not any(
            Path(p).exists()
            for p in (
                "/workspace",
                "/input",
                "/run/docker.sock",
                "/packets",
                "/private",
                "/vault",
            )
        )
    )
    must(not {"HTTP_PROXY", "HTTPS_PROXY", "CAIRN_DSN", "DEEPSEEK_API_KEY"} & os.environ.keys())
    if role == "installed":
        inventory(*args)
        return
    os.environ.update(
        UV_PYTHON_DOWNLOADS="never",
        UV_LINK_MODE="copy",
        SOURCE_DATE_EPOCH="1700000000",
        PYTHONDONTWRITEBYTECODE="1",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        PATH=f"{BIN}:/usr/bin:/bin",
        RAYON_NUM_THREADS="2",
        TZ="UTC",
        LC_ALL="C.UTF-8",
    )
    must(uv("--version").split()[:2] == [b"uv", b"0.12.8"])
    uv("venv", "--quiet", "--python", PY, BIN.parent)
    install(*sorted(Path("/wheels").glob("*.whl")))
    if role == "upstream":
        upstream(args)
    elif role == "build":
        build()
    else:
        must(role == "invoke")
        application(*args)


if __name__ == "__main__":
    main()
