"""Build a fresh wheel offline and exercise it against a disposable, isolated database."""

import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from cloud.codex.p15b import isolate
from cloud.codex.p15b.common import PATH, ROOT, receive, send
from evaluation.development.flash.construction.trial.ledger import require

UV = isolate.CACHE / "uv-0.12.8/bin/uv"
CACHE = isolate.HOME / ".cache/uv"
CASES = {
    "scale": ("p17_scale.py",),
    "benchmark": ("p17_benchmark.py",),
    "index": ("p17_index.py",),
    "profile": ("p17_profile.py",),
    "product": ("p17_product.py", "p17_release.py", "dsh_product_case.py"),
    "interface-stock": ("p17_metadata.py::test_fresh_installed_interface",),
    "interface-candidate": ("p17_metadata.py",),
}
PROJECTS = ("discovery", "handoff", "line", "retrieval", "transfer")
CASES.update({name: (f"/ops/{name}.py",) for name in PROJECTS})


def supervisor(group):
    with tempfile.TemporaryDirectory() as tmp:
        ipc = Path(tmp)
        with isolate.database(ipc) as connection:
            cmd = isolate.sandbox("worker", ipc)
            i = cmd.index("--remount-ro")
            cmd[i:i] = ["--ro-bind", str(CACHE), "/uv"]
            if group in PROJECTS:
                cmd[i:i] = ["--ro-bind", "/ops", "/ops", "--ro-bind", "/input", "/input"]
            with subprocess.Popen(
                [*cmd[:-1], "cloud.codex.p17.suite", "installed", group],
                env={"PATH": PATH},
                stdin=subprocess.PIPE,
            ) as child:
                send(connection, child.stdin)
                child.stdin.close()
                result = child.wait()
    print("CLEAN" if result == 0 else "CLEAN_AFTER_FAILURE", flush=True)
    require(result == 0, "Installed suite failed")


def build(root, *, group):
    """The test interpreter has no editable install or source checkout on its import path."""
    src = root / "build"
    src.mkdir()
    for name in ("pyproject.toml", "uv.lock", "README.md"):
        shutil.copyfile(ROOT / name, src / name)
    shutil.copytree(
        ROOT / "src/cairn",
        src / "src/cairn",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    if group == "interface-candidate":
        from cloud.codex.p17.tasks.variant import prepare

        prepare(src)
    cache = root / "uv"
    shutil.copytree("/uv", cache, symlinks=True)
    env = dict(
        os.environ,
        UV_OFFLINE="1",
        UV_LINK_MODE="copy",
        UV_CACHE_DIR=str(cache),
        UV_PYTHON_DOWNLOADS="never",
        UV_PROJECT_ENVIRONMENT=str(root / "venv"),
        SOURCE_DATE_EPOCH="1700000000",
    )

    def uv(*args):
        subprocess.run(
            [UV, *args], env=env, cwd=src, stdin=subprocess.DEVNULL, check=True, timeout=180
        )

    require(
        subprocess.check_output([UV, "--version"]).split()[:2] == [b"uv", b"0.12.8"],
        "uv version",
    )
    uv("sync", "--quiet", "--frozen", "--no-install-project", "--python", sys.executable)
    python = root / "venv/bin/python"
    uv("build", "--quiet", "--wheel", "--python", python)
    (wheel,) = (src / "dist").glob("*.whl")
    uv("pip", "install", "--quiet", "--no-deps", "--python", python, wheel)
    subprocess.run(
        [
            python,
            "-IBc",
            "import cairn, pathlib, sys; "
            "assert pathlib.Path(cairn.__file__).resolve().is_relative_to(sys.prefix)",
        ],
        cwd=root,
        check=True,
    )
    print("INSTALLED", wheel.name, flush=True)
    return python


def installed(group):
    require(
        not Path("/run/docker.sock").exists()
        and {n for _, n in socket.if_nameindex()} == {"lo"},
        "Not isolated",
    )
    connection = receive()
    port = connection["port"]
    require(type(port) is int and 0 < port < 65536, "Invalid database port")
    with tempfile.TemporaryDirectory(dir="/run") as tmp:
        root = Path(tmp)
        python = build(root, group=group)
        if group in ("interface-stock", "interface-candidate"):
            from cloud.codex.p17.tasks.variant import verify_install

            verify_install(python, group)
        with subprocess.Popen(
            [
                "/usr/bin/systemd-socket-activate",
                f"--listen=127.0.0.1:{port}",
                "/usr/lib/systemd/systemd-socket-proxyd",
                "/ipc/pg.sock",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={},
        ) as relay:
            try:
                env = dict(
                    os.environ,
                    CAIRN_DSN=f"postgresql://postgres:{connection['password']}@127.0.0.1:{port}/cairn_flash",
                    PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
                )
                subprocess.run(
                    [
                        python,
                        "-IB",
                        "-m",
                        "pytest",
                        "-p",
                        "no:cacheprovider",
                        "-qs",
                        "--tb=short",
                        "-o",
                        f"pythonpath={ROOT}",  # test helpers live outside src/
                        *(ROOT / "tests/integration" / f for f in CASES[group]),
                    ],
                    cwd=root,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    check=True,
                )
            finally:
                relay.terminate()
                relay.wait(timeout=10)


if __name__ == "__main__":
    os.umask(0o077)
    role, group = sys.argv[1:]
    require(
        __debug__
        and group in CASES
        and not {"CAIRN_DSN", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "GITHUB_ACTIONS"}
        & os.environ.keys(),
        "Unexpected environment",
    )
    {"installed": installed, "supervisor": supervisor}[role](group)
