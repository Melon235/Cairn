"""Rehydrate the original path-bound Cairn revisions into an isolated local projection."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

G = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(G))
from runtime import ROOT, W, read, sha, stamp, tree, write  # noqa: E402

OLD = Path(os.environ["O"]).resolve()
QUESTIONS = ("22025", "22040")
SEAL = "b0f4b0cede379485c9419b3549527ac1f3abfa719f266e38161dd7da4d0033ca"


def prior():
    proof = OLD / "proof"
    assert OLD != W and not W.is_relative_to(OLD)
    assert sha((proof / "SHA256SUMS").read_bytes()) == SEAL
    subprocess.run(["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=proof, check=True)
    for old, exported in (("freeze", "frozen"), ("results", "results")):
        assert (proof / (old + ".json")).read_bytes() == (G / (exported + ".json")).read_bytes()
    return read(proof / "freeze.json")


def bind_copy(q, original):
    """The original path must exist for root_digest. Never replace an existing directory."""
    here = W / "cases" / q
    src = OLD / "cases" / q
    config = read(src / "private/config.json")
    checkout = src / "base"
    assert checkout == Path(config["repo_root"]) and not checkout.is_symlink()
    assert not checkout.exists() and not (here / "store").exists()
    assert read(here / "origin.json") == original["origin"]
    assert read(src / "build.json") == original["history"]
    assert stamp(tree(here / "base")) == original["input"]
    shutil.copytree(src / "store", here / "store", symlinks=True)
    (here / "private").mkdir()
    write(here / "private/config.json", dict(config, home=str(here / "store")))
    write(here / "build.json", original["history"])
    (here / "base/.cairn").mkdir()
    shutil.copyfile(src / "private/project.yaml", here / "base/.cairn/project.yaml")
    shutil.copytree(here / "base", checkout, symlinks=True)
    stat = checkout.stat()
    write(
        here / "scratch.json",
        dict(dev=stat.st_dev, inode=stat.st_ino, tree=stamp(tree(checkout))),
    )


def release(q):
    here = W / "cases" / q
    checkout = OLD / "cases" / q / "base"
    stat = checkout.lstat()
    assert read(here / "scratch.json") == dict(
        dev=stat.st_dev, inode=stat.st_ino, tree=stamp(tree(checkout))
    )
    assert tree(checkout) == tree(here / "base")
    shutil.rmtree(checkout)


def main():
    os.umask(0o077)
    if not __debug__ or sys.argv[1:] not in (["restore"], ["release"]):
        sys.exit("Choose restore or release without -O")
    prev = prior()
    if sys.argv[1] == "release":
        for q in QUESTIONS:
            release(q)
        prior()
        return
    assert not (W / "runs").exists()
    for q in QUESTIONS:
        bind_copy(q, prev["tasks"][q])
    subprocess.run(
        [ROOT / ".venv/bin/python", "-I", "-B", G / "seed.py", *QUESTIONS], check=True
    )
    for q in QUESTIONS:
        assert read(W / "cases" / q / "reimport.json") == prev["tasks"][q]["repeat"]
    print("Same source trees, memory commits and idempotent import checks.")


if __name__ == "__main__":
    main()
