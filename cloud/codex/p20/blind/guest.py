"""Ephemeral worker entry point. Inputs are a source tree OR a wheel and selected tests."""

import json
import os
import shutil
import socket
import sys
from pathlib import Path


def main(mode):
    sys.path.insert(0, "/")
    from prior import BIN, ENV, PYTHON, TMP, build, install, run, uv

    assert __debug__ and sys.version_info[:3] == (3, 11, 16)
    assert {name for _, name in socket.if_nameindex()} == {"lo"}
    assert not any(
        Path(path).exists()
        for path in (
            "/workspace",
            "/run/docker.sock",
            "/blind",
            "/results",
            "/archives",
            "/assessment",
        )
    )
    assert (
        not {"DEEPSEEK_API_KEY", "OPENAI_API_KEY", "CAIRN_DSN", "HTTP_PROXY", "HTTPS_PROXY"}
        & os.environ.keys()
    )
    os.environ.update(
        PATH=f"{BIN}:/usr/bin:/bin",
        UV_PYTHON_DOWNLOADS="never",
        UV_LINK_MODE="copy",
        RAYON_NUM_THREADS="2",
        SOURCE_DATE_EPOCH="1700000000",
        PYTHONDONTWRITEBYTECODE="1",
    )
    assert uv("--version").split()[:2] == [b"uv", b"0.12.8"]
    uv("venv", "--quiet", "--python", PYTHON, ENV)
    install(*sorted(Path("/wheels").glob("*.whl")))
    if mode == "build":
        assert not any(
            Path(p).exists() for p in ("/tests", "/source/tests", "/spec", "/artifact")
        )
        build()
        return {"built": True}
    assert mode == "test" and not any(Path(p).exists() for p in ("/source", "/out"))
    (wheel,) = Path("/artifact").glob("*.whl")
    install(wheel)
    shutil.copytree("/tests", TMP / "tests")
    result = run([BIN / "python", "-IB", "/runner.py"], timeout=320)
    assert result.returncode == 0
    raw = (TMP / "observation").read_bytes()
    assert len(raw) <= 4096
    return json.loads(raw)


if __name__ == "__main__":
    os.umask(0o077)
    print(json.dumps(main(sys.argv[1]), sort_keys=True))
