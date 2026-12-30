"""Extend the frozen P2.2 install procedure with verification of all navigation sources."""

import base64
import csv
import ensurepip
import shutil
import subprocess
import zipfile
from pathlib import Path

from cloud.codex.p20.recovery import artifacts, package
from cloud.codex.p21 import installer, review
from cloud.codex.p21.core import ROOT, exact, file, load, need, sha

WORK = installer.WORK
VENV = WORK / "venv"
LIB = VENV / "lib/python3.11/site-packages"
PACKAGES = ("cairn", "cairn_continuity", "cairn_navigation")


def receipt(wheel):
    (dist,) = LIB.glob("cairn_project_memory-*.dist-info")
    where = load(dist / "direct_url.json")
    exact(where["url"], wheel.as_uri())
    exact(where["archive_info"]["hashes"]["sha256"], artifacts.content(wheel))
    need(file(dist / "INSTALLER") == b"pip\n")
    registry = dist / "RECORD"
    expected = {
        p
        for folder in (*(LIB / pkg for pkg in PACKAGES), dist)
        for p in folder.rglob("*")
        if p.is_file()
    }
    expected.add(VENV / "bin/cairn")
    seen = set()
    with registry.open(newline="", encoding="utf8") as stream:
        for name, check, size in csv.reader(stream, strict=True):
            p = (LIB / name).resolve(strict=True)
            need(p in expected and p not in seen and not (LIB / name).is_symlink(), "MEMBER")
            seen.add(p)
            if p == registry:
                need(check == size == "")
            else:
                data = file(p)
                value = base64.urlsafe_b64encode(bytes.fromhex(sha(data))).rstrip(b"=").decode()
                need(size == str(len(data)) and check == "sha256=" + value, "RECORD")
    need(seen == expected)
    with zipfile.ZipFile(wheel) as pack:
        need(len(pack.namelist()) == len(set(pack.namelist())))
        for folder in PACKAGES:
            original = ROOT / "src" / folder
            sources = {
                p.relative_to(original.parent).as_posix(): file(p)
                for p in original.rglob("*")
                if p.suffix in {".py", ".sql"}
            }
            need(
                sources
                and sorted(sources)
                == sorted(p for p in pack.namelist() if p.startswith(folder + "/"))
            )
            need(
                all(
                    file(LIB / name) == pack.read(name) == data
                    for name, data in sources.items()
                )
            )


def build():
    python, base = installer.new_install()
    exact(base, review.build_spec(), "OLD_IMAGE")
    work = WORK / "release"
    work.mkdir()
    for name in ["pyproject.toml", "uv.lock", "README.md"]:
        shutil.copyfile(ROOT / name, work / name)
    for folder in PACKAGES:
        shutil.copytree(
            ROOT / "src" / folder,
            work / "src" / folder,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    env = dict(
        HOME=str(WORK),
        PATH="/usr/bin:/bin",
        LANG="C.UTF-8",
        UV_CACHE_DIR=str(WORK / "cache"),
        UV_PYTHON_DOWNLOADS="never",
        UV_PROJECT_ENVIRONMENT=str(VENV),
        UV_OFFLINE="1",
        UV_LINK_MODE="copy",
        SOURCE_DATE_EPOCH="1700000000",
        PYTHONDONTWRITEBYTECODE="1",
    )

    def run(args):
        subprocess.run(
            args,
            env=env,
            cwd=work,
            stdin=subprocess.DEVNULL,
            timeout=180,
            capture_output=True,
            check=True,
        )

    run([package.UV, "--no-config", "build", "--wheel", "--python", python])
    (wheel,) = (work / "dist").glob("*.whl")
    pip = Path(ensurepip.__file__).parent / "_bundled/pip-24.0-py3-none-any.whl"
    exact(
        artifacts.content(pip),
        "ba0d021a166865d2265246961bec0152ff124de910c5cc39f1156ce3fa7c69dc",
    )
    run(
        [
            python,
            "-IB",
            "-c",
            "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));"
            "runpy.run_module('pip',run_name='__main__',alter_sys=True)",
            pip,
            "--isolated",
            "--disable-pip-version-check",
            "--no-input",
            "--no-cache-dir",
            "install",
            "--force-reinstall",
            "--no-index",
            "--no-compile",
            "--no-deps",
            wheel,
        ]
    )
    receipt(wheel)
    identity = artifacts.files(VENV)
    return wheel, dict(wheel=artifacts.content(wheel), **identity)
