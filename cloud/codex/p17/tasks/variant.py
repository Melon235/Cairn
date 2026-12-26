"""Experimental wheel only. Apply an exact reviewed worker diff to disposable sources."""

import hashlib
import subprocess
from pathlib import Path

from cloud.codex.p15b.common import ROOT
from evaluation.development.flash.construction.trial.ledger import require

PATH = "src/cairn/_probe_worker.py"
BEFORE = "cd43a7da852399cbb02ca61c97142a90227fb5a951433aee43cd6de6885f628d"
AFTER = "3d1d2d9e9bb2d9ffda1d78e8fc79424bf4ad57a19e44ec570d32b8f75804b20c"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare(folder):
    target = folder / PATH
    require(
        folder.resolve() == folder
        and folder.is_relative_to("/run")
        and folder.name == "build"
        and target.resolve() == target
        and target.stat().st_nlink == 1
        and digest(target) == digest(ROOT / PATH) == BEFORE,
        "Expected unmodified disposable build",
    )
    patch = Path(__file__).with_name("worker.patch").read_bytes()
    # Check and restrict this diff to one file. Never apply it in the checkout.
    for flags in (["--check"], []):
        subprocess.run(
            ["git", "apply", "--whitespace=error-all", *flags, "--include=" + PATH, "-"],
            input=patch,
            capture_output=True,
            check=True,
            cwd=folder,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1"},
            timeout=10,
        )
    require(digest(target) == AFTER and digest(ROOT / PATH) == BEFORE, "Worker digest")


def verify_install(python, group):
    """Use equivalent bytecode and installation layout in both disposable environments."""
    require(group in {"interface-stock", "interface-candidate"}, "Unknown worker build")
    site = python.parent.parent / "lib/python3.11/site-packages"
    wanted = AFTER if group == "interface-candidate" else BEFORE
    installed = site / "cairn/_probe_worker.py"
    require(
        site.resolve() == site
        and site.is_relative_to("/run")
        and not any(p.is_symlink() for p in site.rglob("*"))
        and digest(installed) == wanted
        and digest(ROOT / PATH) == BEFORE,
        "Wrong isolated install",
    )
    subprocess.run(
        [
            python,
            "-ISB",
            "-m",
            "compileall",
            "-q",
            "-f",
            "--invalidation-mode",
            "checked-hash",
            site,
        ],
        env={},
        stdin=subprocess.DEVNULL,
        timeout=90,
        check=True,
    )
    require(digest(installed) == wanted, "Installed worker changed")
