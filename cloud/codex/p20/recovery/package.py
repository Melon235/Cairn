"""Build and install the product offline. Include no project database or editable package."""

import base64
import csv
import ensurepip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

from .artifacts import BASE

PY = Path(sys.executable).resolve().parents[1]
CACHE = Path("/workspace/.cairn-p1/home/.cache")
UV = CACHE / "cairn-codex/uv-0.12.8/bin/uv"
REPO = Path("/workspace/Cairn")


def installed_receipt(wheel, dest, libs):
    """Require installer provenance plus complete matching RECORD entries for Cairn."""
    (meta,) = libs.glob("cairn_project_memory-*.dist-info")
    direct = json.loads((meta / "direct_url.json").read_bytes())
    assert direct["url"] == wheel.as_uri()
    assert (
        direct["archive_info"]["hashes"]["sha256"]
        == hashlib.sha256(wheel.read_bytes()).hexdigest()
    )
    assert (meta / "INSTALLER").read_text().strip() == "pip"
    receipt = meta / "RECORD"
    actual = set()
    with receipt.open(newline="", encoding="utf-8") as stream:
        for name, checksum, size in csv.reader(stream, strict=True):
            assert not Path(name).is_absolute()
            path = libs / name
            canonical = path.resolve(strict=True)
            assert canonical.is_relative_to(dest) and not path.is_symlink()
            assert canonical not in actual and path.is_file()
            actual.add(canonical)
            if path == receipt:
                assert checksum == size == ""
                continue
            raw = path.read_bytes()
            value = base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()
            assert checksum == "sha256=" + value and size == str(len(raw))
    expected = {p for d in (libs / "cairn", meta) for p in d.rglob("*") if p.is_file()}
    assert actual == expected | {dest / "bin/cairn"}


def install(root):
    src = root / "source"
    src.mkdir()
    for name in ("pyproject.toml", "uv.lock", "README.md"):
        shutil.copyfile(REPO / name, src / name)
    shutil.copytree(
        REPO / "src/cairn",
        src / "src/cairn",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    dest = root / "venv"
    cache = root / "cache"
    shutil.copytree(CACHE / "uv", cache, symlinks=True)
    env = dict(
        HOME=str(root),
        PATH="/usr/bin:/bin",
        LANG="C.UTF-8",
        UV_OFFLINE="1",
        UV_LINK_MODE="copy",
        UV_CACHE_DIR=str(cache),
        UV_PYTHON_DOWNLOADS="never",
        UV_PROJECT_ENVIRONMENT=str(dest),
        SOURCE_DATE_EPOCH="1700000000",
        PYTHONDONTWRITEBYTECODE="1",
    )

    def uv(*args):
        r = subprocess.run(
            [UV, "--no-config", *args],
            stdin=subprocess.DEVNULL,
            cwd=src,
            env=env,
            capture_output=True,
            timeout=200,
        )
        assert not r.returncode

    uv("sync", "--frozen", "--no-dev", "--no-install-project", "--python", sys.executable)
    python = dest / "bin/python"
    uv("build", "--wheel", "--python", python)
    (wheel,) = (src / "dist").glob("*.whl")
    # Use only the installer bundled with our pinned CPython. The direct uv path
    # writes varying cache metadata even when the input wheel bytes are identical.
    installer = Path(ensurepip.__file__).parent / "_bundled/pip-24.0-py3-none-any.whl"
    assert (
        installer.resolve() == installer
        and hashlib.sha256(installer.read_bytes()).hexdigest()
        == "ba0d021a166865d2265246961bec0152ff124de910c5cc39f1156ce3fa7c69dc"
    )
    command = (
        "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));"
        "runpy.run_module('pip',run_name='__main__',alter_sys=True)"
    )
    subprocess.run(
        [
            python,
            "-IB",
            "-c",
            command,
            installer,
            "--isolated",
            "--disable-pip-version-check",
            "--no-input",
            "--no-cache-dir",
            "install",
            "--no-index",
            "--no-compile",
            "--no-deps",
            wheel,
        ],
        cwd=src,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        timeout=200,
    )
    libs = dest / "lib/python3.11/site-packages"
    installed_receipt(wheel, dest, libs)

    def includes(path):
        return {
            p.relative_to(path): p.read_bytes()
            for p in path.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and p.suffix in {".sql", ".py"}
        }

    original = includes(REPO / "src/cairn")
    assert original == includes(libs / "cairn") and Path("first_contact/bridge.py") in original
    return libs, wheel


def inventory(image, src, prefix, skip):
    for path in sorted(src.rglob("*")):
        name = path.relative_to(src)
        if path.is_dir() or set(name.parts) & skip or path.suffix in {".pyc", ".a", ".pth"}:
            continue
        assert not path.is_symlink() and path.is_file()
        image.put(prefix + str(name), path.read_bytes(), execute=os.access(path, os.X_OK))


def product(image, libs):
    for src in ("bin/python3.11", "lib/libpython3.11.so.1.0"):
        image.put("app/" + src, (PY / src).read_bytes(), execute=True)
    image.link("app/bin/python", "python3.11")
    image.link("app/lib/libpython3.11.so", "libpython3.11.so.1.0")
    prefix = "app/lib/python3.11/"
    inventory(
        image,
        PY / "lib/python3.11",
        prefix,
        {
            "__pycache__",
            "site-packages",
            "test",
            "tkinter",
            "idlelib",
            "ensurepip",
            "turtledemo",
        },
    )
    inventory(image, libs, prefix + "site-packages/", {"__pycache__"})
    image.put("usr/local/bin/git", Path("/usr/local/bin/git").read_bytes(), execute=True)
    for program in (
        "git-upload-pack",
        "git-receive-pack",
        "git-upload-archive",
        "git-index-pack",
    ):
        image.link("usr/local/bin/" + program, "git")
    for name in (
        "libc.so.6",
        "libm.so.6",
        "libgcc_s.so.1",
        "libpthread.so.0",
        "libz.so.1",
        "libpcre2-8.so.0",
        "libdl.so.2",
        "librt.so.1",
        "libresolv.so.2",
        "libutil.so.1",
    ):
        path = "lib/x86_64-linux-gnu/" + name
        image.put(path, Path("/" + path).read_bytes(), execute=True)
    image.put(
        "lib64/ld-linux-x86-64.so.2",
        Path("/lib64/ld-linux-x86-64.so.2").read_bytes(),
        execute=True,
    )


def postgres(image):
    with tarfile.open(BASE / "pg-runtime.tar", "r:") as tar:
        for member in tar:
            if member.isdir():
                continue
            assert member.isfile() or member.islnk()
            assert member.name.startswith(
                (
                    "usr/local/bin/",
                    "usr/local/lib/",
                    "usr/local/share/postgresql/",
                    "usr/share/zoneinfo/",
                    "usr/share/icu/",
                    "lib/",
                    "usr/lib/",
                )
            )
            image.put(
                member.name, tar.extractfile(member).read(), execute=bool(member.mode & 0o111)
            )
    image.link("lib/libc.musl-x86_64.so.1", "ld-musl-x86_64.so.1")
    image.put("etc/ld-musl-x86_64.path", b"/lib:/usr/local/lib:/usr/lib\n")
    image.put("etc/nsswitch.conf", b"passwd: files\ngroup: files\nhosts: files\n")
    image.put("etc/os-release", b"NAME=Cairn-test\nID=cairn-test\n")
