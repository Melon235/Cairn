"""Reconstruct submitted trees and rerun only the offline Django judge.

Requires W/proof, W/deps, the frozen local Docker image and R (bare Django).
Never starts dsh or uses model credentials or the Cairn database.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from runtime import G, R, W, read, sha, stamp, tree


def copy_change(proof, folder, rel, identity):
    if not re.fullmatch(r"(?:django|tests)/(?:[\w]+/)*[\w]+\.py", rel):
        raise ValueError("Path outside approved source roots")
    src = proof / "repo" / rel
    dest = folder / "repo" / rel
    assert src.resolve().is_relative_to(proof) and dest.resolve().is_relative_to(folder)
    assert not src.is_symlink() and not dest.is_symlink()
    mode, digest = identity.split(":")
    data = src.read_bytes()
    assert sha(data) == digest
    dest.parent.mkdir(exist_ok=True, parents=True)
    dest.write_bytes(data)
    dest.chmod(0o600 | (int(mode) & 0o111))


def replay(root, job, env):
    slot = job["slot"]
    q = job["q"]
    src = W / "proof/runs" / slot
    output = root / "runs" / slot
    output.mkdir(parents=True)
    verdict = read(src / "verdict.json")
    # Preserve ignored bytecode as inert evidence. It contributes to the
    # sealed filesystem hash and is never copied into a Django test container.
    inert = read(src / "inert.json") if (src / "inert.json").exists() else {}
    assert sorted(inert) == verdict["unexpected"]
    for name in ["session.json", "checks.json"]:
        if (src / name).exists():
            shutil.copyfile(src / name, output / name)
    base = root / "cases" / q / "base"
    shutil.copytree(
        base, output / "repo", ignore=shutil.ignore_patterns(".git", ".cairn"), symlinks=True
    )
    for path, identity in (verdict["sources"] | verdict["new_tests"]).items():
        copy_change(src, output, path, identity)
    for rel, digest in inert.items():
        assert re.fullmatch(r"(?:django|tests)/\w+/__pycache__/\w+\.cpython-312\.pyc", rel)
        assert re.fullmatch("[a-f0-9]{64}", digest)
        data = (src / (digest + ".bin")).read_bytes()
        assert sha(data) == digest
        dest = output / "repo" / rel
        assert dest.resolve().is_relative_to(output) and not dest.exists()
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes(data)
    assert stamp(tree(output / "repo")) == read(output / "session.json")["tree"]
    subprocess.run([sys.executable, "-B", G / "grade.py", slot], env=env, check=True)
    assert read(output / "verdict.json") == verdict
    assert read(output / "observed.json") == read(src / "observed.json")
    return slot


def verify():
    proof = W / "proof"
    fp = read(proof / "freeze.json")
    assert (proof / "freeze.json").read_bytes() == (G / "frozen.json").read_bytes()
    results = read(proof / "results.json")
    assert results == read(G / "results.json")
    assert sha((proof / "meter.json").read_bytes()) == results["meter_sha256"]
    for row in results["sessions"]:
        folder = proof / "runs" / row["slot"]
        assert row["receipt"] == sha((folder / "session.json").read_bytes())
        assert row["outcomes"] == stamp(read(folder / "observed.json"))
    assert stamp(tree(W / "deps")) == fp["test_dependencies"]
    assert (proof / "inspect/image").read_text().strip() == fp["image"]
    assert R.is_dir()
    with tempfile.TemporaryDirectory(dir=W) as tmp:
        root = Path(tmp)
        env = {
            "W": tmp,
            "R": str(R),
            "PATH": os.environ["PATH"],
            "HOME": str(Path.home()),
            "LANG": "C.UTF-8",
        }
        shutil.copyfile(proof / "freeze.json", root / "freeze.json")
        for key in ("inspect", "calibration"):
            shutil.copytree(proof / key, root / key)
        shutil.copytree(W / "deps", root / "deps", symlinks=True)
        subprocess.run([sys.executable, "-I", "-B", G / "bases.py", "4"], env=env, check=True)
        for q, case in fp["tasks"].items():
            base = root / "cases" / q / "base"
            assert read(base.parent / "origin.json") == case["origin"]
            assert stamp(tree(base)) == case["input"]
            # Marker was excluded in the coding container. The frozen diff reader
            # strips it from the trusted source before comparing both trees.
            (base / ".cairn").mkdir()
            (base / ".cairn/project.yaml").write_text(
                json.dumps({"project_id": "django", "policy_version": 1})
            )
        with ThreadPoolExecutor(max_workers=2) as pool:
            slots = list(pool.map(lambda job: replay(root, job, env), fp["order"]))
        print("Identical independent offline scoring", len(slots), "of", len(fp["order"]))


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Assertions must be enabled")
    os.umask(0o077)
    verify()
