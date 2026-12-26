"""Clean-room build or installed-package runner. No other project sources are mounted."""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

PYTHON = "/runtime/bin/python3.11"
TMP = Path("/tmp")
ENV = TMP / "venv"
BIN = ENV / "bin"


def run(args, *, cwd=TMP, timeout=180):
    return subprocess.run(
        args,
        cwd=cwd,
        check=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
    )


def checked(args, *, cwd=TMP):
    result = run(args, cwd=cwd)
    if result.returncode:
        print("STEP_FAILED", Path(args[0]).name, result.returncode, flush=True)
        raise RuntimeError("Build or verification failure")
    return result.stdout


def uv(*args, cwd=TMP):
    return checked(["/uv", "--offline", "--no-config", "--no-cache", *args], cwd=cwd)


def install(*wheels):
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
    assert wheel.is_file() and not wheel.is_symlink()
    shutil.copyfile(wheel, Path("/out") / wheel.name)


def test(directory):
    result = run(
        [
            BIN / "python",
            "-B",
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "-q",
            "--disable-warnings",
            "--tb=no",
            directory,
        ],
        timeout=420,
    )
    output = result.stdout.decode(errors="replace")
    totals = {
        key: int(n)
        for n, key in re.findall(
            r"\b(\d+) (passed|failed|skipped|errors?|xfailed|xpassed)\b",
            output.splitlines()[-1],
        )
    }
    # Parameterized failures count separately, including both legacy quote styles.
    failures = sorted(
        re.findall(
            r"^(?:FAILED|ERROR) [A-Za-z_0-9./-]+::([A-Za-z0-9_]+)",
            output,
            re.MULTILINE,
        )
    )
    if result.returncode not in (0, 1) or not totals or (result.returncode and not failures):
        print("TEST_ERROR", result.returncode, flush=True)
        raise RuntimeError("No reliable test outcome")
    return {"exit": result.returncode, "counts": totals, "failures": failures}


def evaluate(project):
    (wheel,) = Path("/artifact").glob("*.whl")
    if project == "sqlite":
        import compileall
        import py_compile

        assert compileall.compile_dir(
            str(ENV / "lib/python3.11/site-packages"),
            quiet=2,
            invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH,
        )
    install(wheel)
    package, exe, dist, version = (
        ("dotenv", "dotenv", "python-dotenv", "1.2.2")
        if project == "dotenv"
        else ("sqlite_utils", "sqlite-utils", "sqlite-utils", "3.38")
    )
    checked(
        [
            BIN / "python",
            "-IBc",
            (
                f"import {package} as app,sys,pathlib,importlib.metadata; "
                "assert pathlib.Path(app.__file__).resolve().is_relative_to(sys.prefix); "
                f"assert importlib.metadata.version({dist!r}) == {version!r}"
            ),
        ]
    )
    begin = time.monotonic()
    reported = checked([BIN / exe, "--version"]).decode().strip()
    assert reported.endswith("version " + version)
    startup = round(1000 * (time.monotonic() - begin))
    assert not Path("/source").exists()
    shutil.copytree("/public", TMP / "tests")
    if project == "sqlite":
        shutil.copytree("/docs", TMP / "docs")
        checked(
            [
                "/usr/bin/gcc",
                "-fPIC",
                "-shared",
                "-I/headers",
                "tests/ext.c",
                "-o",
                "tests/ext.so",
            ]
        )
    upstream = test("tests")
    report = {"upstream": upstream, "version_ms": startup}
    if project == "dotenv":
        shutil.copyfile("/contract.py", TMP / "test_contract.py")
        report["contract"] = test("test_contract.py")
    else:
        report["orders"] = json.loads(checked([BIN / "python", "-IB", "/orders.py"]))
    return report


def main():
    assert __debug__ and sys.version_info[:3] == (3, 11, 16)
    assert {n for _, n in socket.if_nameindex()} == {"lo"}
    assert not any(
        Path(x).exists() for x in ("/ops", "/workspace", "/run/docker.sock", "/input")
    )
    assert (
        not {"DEEPSEEK_API_KEY", "CAIRN_DSN", "HTTP_PROXY", "HTTPS_PROXY"} & os.environ.keys()
    )
    project, phase = sys.argv[1:]
    assert project in {"dotenv", "sqlite"}
    start = time.monotonic()
    os.environ.update(
        OPENBLAS_NUM_THREADS="1",
        UV_PYTHON_DOWNLOADS="never",
        UV_LINK_MODE="copy",
        RAYON_NUM_THREADS="2",
        SOURCE_DATE_EPOCH="1700000000",
        PYTHONDONTWRITEBYTECODE="1",
        PATH=f"{BIN}:/usr/bin:/bin",
    )
    assert uv("--version").split()[:2] == [b"uv", b"0.12.8"]
    uv("venv", "--quiet", "--python", PYTHON, ENV)
    install(*sorted(Path("/wheels").glob("*.whl")))
    if phase == "build":
        build()
        report = {}
    else:
        assert phase == "test"
        report = evaluate(project)
    print(json.dumps(dict(report, ms=round((time.monotonic() - start) * 1000)), sort_keys=True))


if __name__ == "__main__":
    os.umask(0o077)
    main()
