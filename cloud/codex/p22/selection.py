"""Lock previously unseen engineering reports before developing the P2.2 reader."""

import re
import subprocess
import sys
import tempfile
from pathlib import Path

from cloud.codex.p20 import confirm
from cloud.codex.p20 import selection as old
from cloud.codex.p20.blind import acquire
from cloud.codex.p21.core import digest, exact, need

DJ = "django/django"
SEED = b"Cairn-2.2-heldout-v1\0"
EXCLUDED = re.compile(
    r"\b(?:CVE|XSRF|TLS|crypto\w*|secrets?|tokens?|credentials?|auth\w*|security|"
    r"exploit\w*|vulnerab\w*|sandbox|overflow|bypass|permission\w*|privilege\w*)\b",
    re.I,
)


def pools(django, other, *, disjoint=False):
    previous = [dict(r, project=DJ) for r in old.select(django)] + confirm.select(other)
    prior_ids = {r["identity"] for r in previous}
    prior_revs = {r["base"] for r in previous}
    rows = [dict(r, project=DJ) for r in old.candidates(django)] + list(confirm.eligible(other))
    eligible = []
    for row in rows:
        text = row["text"]
        if (
            row["identity"] in prior_ids
            or row["base"] in prior_revs
            or EXCLUDED.search(text)
            or old.has_path(text)
            or "\n" not in text
            or not 48 <= len(text.encode()) <= 20000
        ):
            continue
        if row["project"] == DJ and len(row["controls"]) != 2:
            continue
        eligible.append(row)
    if disjoint:
        exact(plan(eligible), PLAN)
        previous += select(eligible)
        used = {key: {r[key] for r in previous} for key in ("identity", "base", "text")}
        targets = {(r["project"], r["target"]) for r in previous}
        return [
            r
            for r in eligible
            if (r["project"], r["target"]) not in targets
            and all(r[key] not in used[key] for key in used)
        ]
    return eligible


def candidates(base, *, disjoint=False, partitions=False):
    """Install only the independently pinned parquet decoder into a disposable directory."""
    exact(acquire.checksum(base / "verified.parquet"), old.PARQUET)
    exact(
        acquire.checksum(acquire.WHEELS),
        "b7289b2a40ba5308b5f2348f41fdc2b9b1a4596a0c656409a9d75b7faadd13a6",
    )
    acquire.check_wheels(base)
    (wheel,) = (base / "reader-wheel").glob("*.whl")
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(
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
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            timeout=90,
        )
        sys.path.insert(0, tmp)
        try:
            import duckdb

            need(Path(duckdb.__file__).is_relative_to(tmp) and duckdb.__version__ == "1.4.4")
            with duckdb.connect(
                ":memory:",
                config={
                    "threads": 1,
                    "memory_limit": "300MB",
                    "autoload_known_extensions": False,
                    "autoinstall_known_extensions": False,
                },
            ) as conn:
                conn.execute(
                    "create table tasks as from read_parquet(?)",
                    [str(base / "verified.parquet")],
                )
                conn.execute("set enable_external_access=false")
                django = conn.execute(old.SQL).fetchall()
                other = conn.execute(confirm.SQL).fetchall()
                if partitions:
                    need(not disjoint)
                    previous = [
                        dict(r, project=DJ) for r in old.select(django)
                    ] + confirm.select(other)
                    return previous, pools(django, other), pools(django, other, disjoint=True)
                return pools(django, other, disjoint=disjoint)
        finally:
            sys.path.pop(0)


QUOTAS = {
    "db/models": 4,
    "db/migrations": 2,
    "contrib/admin": 2,
    "core": 1,
    "forms": 2,
    "utils": 1,
    "astropy/astropy": 2,
    "matplotlib/matplotlib": 4,
    "pydata/xarray": 4,
    "scikit-learn/scikit-learn": 4,
    "sphinx-doc/sphinx": 4,
}


def select(rows):
    sample = []
    used = set()
    for bucket, limit in QUOTAS.items():
        eligible = [
            r
            for r in rows
            if r.get("group", r["project"]) == bucket and confirm.SYMBOL.search(r["text"])
        ]
        n = 0
        for r in sorted(eligible, key=lambda v: old.digest(SEED + v["identity"].encode())):
            if r["base"] in used:
                continue
            used.add(r["base"])
            sample.append(r)
            n += 1
            if n == limit:
                break
        need(n == limit, "TOO_FEW")
    for attr in ["identity", "base", "text"]:
        need(len({r[attr] for r in sample}) == len(sample) == 30)
    return sample


def plan(rows):
    return digest(
        [[r["project"], r["identity"], r["base"], digest(r["text"])] for r in select(rows)]
    )


PLAN = "9149ab93029d9f0d138f6024cb39fcce730235fff5bfad939a49d029d0b56a84"


def locked(base):
    rows = candidates(base)
    exact(plan(rows), PLAN, "SAMPLE")
    return select(rows)
