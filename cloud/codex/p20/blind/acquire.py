"""Fetch only pinned public artifacts. No model client, Git credentials or private stores."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from cloud.codex.p20 import selection as sel

HERE = Path(__file__).resolve().parent
BASE = Path("/workspace/cairn-progress/P20/C")
WHEELS = HERE / "wheels.json"
LOCK = HERE / "archives.json"
RUNTIME = Path("/workspace/.cairn-p1/home/.cache/cairn-codex/uv-0.12.8/bin/uv")
ARCHIVE_LIMIT = 64 * 1024 * 1024


def private(path):
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    sel.require(
        path.resolve() == path
        and path.is_dir()
        and path.stat().st_uid == os.getuid()
        and path.stat().st_mode & 0o077 == 0,
        "Private directory required",
    )
    return path


def regular(path):
    sel.require(
        path.is_file()
        and path.resolve() == path
        and path.stat().st_nlink == 1
        and path.stat().st_size <= ARCHIVE_LIMIT,
        "Untrusted file",
    )
    return path


def checksum(path):
    with regular(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def request(url):
    origins = (
        "https://pypi.org/pypi/",
        "https://files.pythonhosted.org/packages/",
        "https://huggingface.co/datasets/princeton-nlp/SWE-bench_Verified/",
        "https://codeload.github.com/django/django/tar.gz/",
    )
    sel.require(
        url.startswith(origins)
        and re.fullmatch(r"https://[A-Za-z0-9_./-]+", url)
        and ".." not in url,
        "Public inputs only",
    )
    options = [
        "-qsf",
        "--max-time",
        "90",
        "--retry",
        "2",
        "--retry-max-time",
        "180",
        "--proto",
        "=https",
        "--proto-redir",
        "=https",
        "--max-filesize",
        str(ARCHIVE_LIMIT),
    ]
    if url.startswith(origins[2]):
        options.extend(["--location", "--max-redirs", "5"])
    proc = subprocess.run(
        ["/usr/bin/curl", *options, url],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=280,
        env={
            k: v
            for k, v in os.environ.items()
            if k in {"HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"}
        },
    )
    sel.require(
        not proc.returncode and 0 < len(proc.stdout) <= ARCHIVE_LIMIT,
        f"Acquisition stopped ({proc.returncode})",
    )
    return proc.stdout


def fetch(path, url, pin):
    if not path.exists():
        body = request(url)
        sel.require(not pin or sel.digest(body) == pin, "Download digest mismatch")
        with path.open("xb") as f:
            f.write(body)
    got = checksum(path)
    sel.require(not pin or got == pin, "Cache digest mismatch")
    return got


def wheelhouse(base):
    plan = json.loads(regular(WHEELS).read_bytes())
    sel.require(
        checksum(WHEELS) == "b7289b2a40ba5308b5f2348f41fdc2b9b1a4596a0c656409a9d75b7faadd13a6",
        "Dependency lock",
    )
    for name, where in plan.items():
        file = where["file"]
        dest = private(base / ("reader-wheel" if name == "duckdb" else "wheels")) / file
        if dest.exists():
            sel.require(checksum(dest) == where["sha256"], "Unapproved wheel")
            continue
        meta = json.loads(request(f"https://pypi.org/pypi/{name}/{where['version']}/json"))
        (item,) = [
            f
            for f in meta["urls"]
            if not f["yanked"]
            and f["filename"] == file
            and f["digests"]["sha256"] == where["sha256"]
        ]
        fetch(dest, item["url"], where["sha256"])
    check_wheels(base)
    return plan


def check_wheels(base):
    plan = json.loads(regular(WHEELS).read_bytes())
    for tool in (True, False):
        root = base / ("reader-wheel" if tool else "wheels")
        expected = {r["file"]: r["sha256"] for k, r in plan.items() if (k == "duckdb") == tool}
        sel.require(
            {p.name: checksum(p) for p in root.iterdir()} == expected, "Wrong wheel inventory"
        )


def load(base):
    """The dataset decoder uses a disposable, hash-verified binary wheel, no plugins."""
    src = base / "verified.parquet"
    sel.require(checksum(src) == sel.PARQUET, "Wrong benchmark input")
    check_wheels(base)
    (wheel,) = (base / "reader-wheel").glob("*.whl")
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        decoder = Path(tmp) / "tool"
        check = subprocess.run(
            [
                RUNTIME,
                "--offline",
                "--no-config",
                "--no-cache",
                "pip",
                "install",
                "--target",
                decoder,
                "--python",
                sys.executable,
                "--no-build",
                "--no-deps",
                "--no-index",
                wheel,
            ],
            capture_output=True,
            timeout=90,
        )
        sel.require(check.returncode == 0, "Decoder install")
        sys.path.insert(0, str(decoder))
        import duckdb

        sel.require(
            Path(duckdb.__file__).is_relative_to(decoder) and duckdb.__version__ == "1.4.4",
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
            db.execute("create table tasks as from read_parquet(?)", [str(src)])
            db.execute("set enable_external_access=false")
            return sel.select(db.execute(sel.SQL).fetchall())
        finally:
            db.close()
            sys.path.pop(0)


def archive(path, commit):
    sel.require(re.fullmatch("[a-f0-9]{40}", commit), "Bad source pin")
    with tarfile.open(regular(path), "r:gz") as tar:
        header = tar.next()
        sel.require(
            header and header.isdir() and header.name == "django-" + commit, "Wrong source root"
        )
        if "comment" in tar.pax_headers:
            sel.require(tar.pax_headers["comment"] == commit, "Wrong source revision")


def acquire(base=BASE):
    private(base)
    dataset = "https://huggingface.co/datasets/princeton-nlp/SWE-bench_Verified/resolve/"
    fetch(
        base / "verified.parquet",
        dataset + sel.DATASET + "/data/test-00000-of-00001.parquet",
        sel.PARQUET,
    )
    wheelhouse(base)
    cases = load(base)
    print(
        "MATERIALS",
        len(cases),
        sum(len(r["failed"]) for r in cases),
        sum(len(r["controls"]) for r in cases),
        flush=True,
    )
    archives = private(base / "archives")
    known = json.loads(regular(LOCK).read_bytes()) if LOCK.exists() else None
    sources = {}
    for i, case in enumerate(cases, 1):
        commit = case["base"]
        sel.require(re.fullmatch("[a-f0-9]{40}", commit), "Invalid revision")
        path = archives / (commit + ".tar.gz")
        got = fetch(
            path,
            "https://codeload.github.com/django/django/tar.gz/" + commit,
            known[commit] if known is not None else None,
        )
        archive(path, commit)
        sources[commit] = got
        print("ARCHIVE", i, flush=True)
    sel.require(len(sources) == 24, "Incomplete archives")
    if known is None:
        with (base / "first-observation.json").open("x") as handle:
            json.dump(sources, handle, sort_keys=True, indent=2)
            handle.write("\n")
        print("INITIAL_OBSERVATION", checksum(base / "first-observation.json"))
    else:
        sel.require(known == sources, "Changed archive inventory")
        print("PINNED", checksum(LOCK))


if __name__ == "__main__":
    sel.require(
        __debug__ and not os.getenv("GITHUB_ACTIONS") and len(sys.argv) == 1,
        "Local acquisition only",
    )
    os.umask(0o077)
    acquire()
