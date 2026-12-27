"""Produce single-project packets under the predeclared whole-package rule."""

import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from cloud.codex.p20 import confirm
from cloud.codex.p20.blind import acquire
from cloud.codex.p20.blind.acquire import BASE, checksum, private, regular
from cloud.codex.p20.blind.packet import encode, inventory, relative, save
from cloud.codex.p20.selection import PARQUET, require

ROOT = BASE / "extension"
PIN = "07924ae9acad780ec328b88c14c5cd1fc40fb594840cba00b14676778f83a636"
LOCK = Path(__file__).with_name("archives.json")


def cases():
    require(
        checksum(LOCK) == PIN and checksum(BASE / "verified.parquet") == PARQUET, "Source drift"
    )
    require(
        checksum(acquire.WHEELS)
        == "b7289b2a40ba5308b5f2348f41fdc2b9b1a4596a0c656409a9d75b7faadd13a6",
        "Dependency drift",
    )
    acquire.check_wheels(BASE)
    (wheel,) = (BASE / "reader-wheel").glob("*.whl")
    with tempfile.TemporaryDirectory() as tmp:
        result = subprocess.run(
            [
                acquire.RUNTIME,
                "--offline",
                "--no-config",
                "--no-cache",
                "pip",
                "install",
                "--target",
                tmp,
                "--python",
                sys.executable,
                "--no-index",
                "--no-build",
                "--no-deps",
                wheel,
            ],
            capture_output=True,
            timeout=90,
        )
        require(result.returncode == 0, "Missing decoder")
        sys.path.insert(0, tmp)
        import duckdb

        require(
            Path(duckdb.__file__).is_relative_to(tmp) and duckdb.__version__ == "1.4.4",
            "Unexpected decoder",
        )
        db = duckdb.connect(
            ":memory:",
            config={
                "threads": 1,
                "memory_limit": "300MB",
                "autoload_known_extensions": False,
                "autoinstall_known_extensions": False,
            },
        )
        try:
            db.execute(
                "create table tasks as from read_parquet(?)", [str(BASE / "verified.parquet")]
            )
            db.execute("set enable_external_access=false")
            return confirm.select(db.execute(confirm.SQL).fetchall())
        finally:
            db.close()
            sys.path.pop(0)


def download(project, commit, path, expected):
    require(project in confirm.ROOTS and re.fullmatch("[a-f0-9]{40}", commit), "Unsafe repo")
    if not path.exists():
        url = f"https://codeload.github.com/{project}/tar.gz/{commit}"
        job = subprocess.run(
            [
                "/usr/bin/curl",
                "-qsf",
                "--max-time",
                "120",
                "--retry",
                "2",
                "--retry-max-time",
                "220",
                "--proto",
                "=https",
                "--max-filesize",
                str(acquire.ARCHIVE_LIMIT),
                url,
            ],
            env={
                k: v
                for k, v in os.environ.items()
                if k in {"HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"}
            },
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=340,
        )
        require(
            job.returncode == 0 and confirm.digest(job.stdout) == expected,
            "Public download failed",
        )
        save(path, job.stdout)
    require(checksum(path) == expected, "Wrong archive")


def valid(name, project):
    return str(relative(name)).startswith(confirm.ROOTS[project] + "/") and confirm.production(
        name
    )


def files(path, project, commit):
    require(project in confirm.ROOTS and re.fullmatch("[a-f0-9]{40}", commit), "Unknown source")
    expected = json.loads(regular(LOCK).read_bytes())[commit]
    require(checksum(LOCK) == PIN and checksum(path) == expected, "Archive drift")
    prefix = project.split("/")[1] + "-" + commit + "/"
    total = 0
    tree = {}
    with tarfile.open(path, "r:gz") as archive:
        item = archive.next()
        require(
            item.isdir()
            and item.name + "/" == prefix
            and archive.pax_headers.get("comment", commit) == commit,
            "Checkout drift",
        )
        for item in archive:
            if item.isdir():
                continue
            require(item.name.startswith(prefix), "Untrusted source")
            name = item.name.removeprefix(prefix)
            if not name.startswith(confirm.ROOTS[project] + "/") or not confirm.production(
                name
            ):
                continue
            total += item.size
            require(
                valid(name, project)
                and item.isfile()
                and 0 <= item.size <= 2 * 1024 * 1024
                and name not in tree
                and total <= 32 * 1024 * 1024
                and len(tree) < 4096,
                "Invalid package subtree",
            )
            tree[name] = archive.extractfile(item).read()
    require(tree, "Empty package")
    return tree


def capture(i, case):
    project, commit = case["project"], case["base"]
    tree = files(ROOT / "archives" / (commit + ".tar.gz"), project, commit)
    return dict(ordinal=i, project=project, task=case["text"], tree=inventory(tree)), tree


def check(root):
    require(
        root.resolve() == root
        and sorted(p.name for p in root.iterdir()) == ["code", "request.json"],
        "Invalid packet",
    )
    record = json.loads(regular(root / "request.json").read_bytes())
    require(
        set(record) == {"ordinal", "project", "task", "tree"}
        and record["project"] in confirm.ROOTS
        and type(record["ordinal"]) is int
        and 1 <= record["ordinal"] <= 24
        and isinstance(record["task"], str)
        and 0 < len(record["task"].encode()) <= 24000,
        "Unexpected task",
    )
    code = root / "code"
    require(code.is_dir() and not code.is_symlink(), "Unsafe project")
    tree = {}
    for p in code.rglob("*"):
        require(not p.is_symlink(), "Symlink")
        if p.is_dir():
            continue
        name = p.relative_to(code).as_posix()
        require(valid(name, record["project"]), "Extra source")
        tree[name] = regular(p).read_bytes()
    require(tree and inventory(tree) == record["tree"], "Modified tree")
    return record, tree


def prepare():
    private(ROOT)
    packets = private(ROOT / "subject")
    archives = private(ROOT / "archives")
    private(ROOT / "predictions")
    known = json.loads(regular(LOCK).read_bytes())
    for i, case in enumerate(cases(), 1):
        project, commit = case["project"], case["base"]
        download(project, commit, archives / (commit + ".tar.gz"), known[commit])
        record, tree = capture(i, case)
        base = packets / f"{i:02}"
        if not base.exists():
            with tempfile.TemporaryDirectory(dir=packets) as tmp:
                staging = Path(tmp) / "new"
                for name, body in tree.items():
                    p = staging / "code" / name
                    p.parent.mkdir(parents=True, exist_ok=True)
                    save(p, body)
                save(staging / "request.json", encode(record))
                staging.rename(base)
        require(check(base) == (record, tree), "Packet mismatch")
        print("PACKED", i, project, len(tree), flush=True)
    require(len(list(packets.iterdir())) == len(known) == 24, "Unexpected input inventory")
    print("READY", confirm.PLAN)


if __name__ == "__main__":
    require(
        __debug__ and not os.getenv("GITHUB_ACTIONS") and len(sys.argv) == 1, "Local use only"
    )
    os.umask(0o077)
    prepare()
