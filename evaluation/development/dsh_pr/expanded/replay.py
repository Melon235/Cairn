"""Rebuild the two pre-PR trees and regrade four sealed changes, offline only."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
os.environ.setdefault("O", str(HERE))
from rejudge import copy_change  # noqa: E402
from runtime import G, R, W, read, sha, stamp, tree  # noqa: E402
from verify import DIGEST, contract  # noqa: E402


def replay(root, job, env):
    """Match the frozen transplant and also preserve cache files in nested modules."""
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
        assert re.fullmatch(r"(?:django|tests)/(?:\w+/)*__pycache__/\w+\.cpython-312\.pyc", rel)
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


def main():
    os.umask(0o077)
    f = contract()
    proof = W / "proof"
    subprocess.run(["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=proof, check=True)
    subprocess.run(
        [sys.executable, "-I", "-B", HERE / "verify.py", "--evidence"],
        env={**os.environ, "W": str(proof)},
        check=True,
    )
    assert sha((proof / "freeze.json").read_bytes()) == DIGEST
    assert stamp(tree(W / "deps")) == f["test_dependencies"]
    assert (proof / "inspect/image").read_text().strip() == f["image"]
    with tempfile.TemporaryDirectory(dir=W) as td:
        out = Path(td)
        env = {
            "W": td,
            "R": str(R),
            "PATH": os.environ["PATH"],
            "HOME": str(Path.home()),
            "LANG": "C.UTF-8",
        }
        shutil.copyfile(proof / "freeze.json", out / "freeze.json")
        for sub in ("inspect", "calibration"):
            shutil.copytree(proof / sub, out / sub)
        shutil.copytree(W / "deps", out / "deps", symlinks=True)
        subprocess.run([sys.executable, "-I", "-B", G / "bases.py", "2"], env=env, check=True)
        for q, task in f["tasks"].items():
            base = out / "cases" / q / "base"
            assert read(base.parent / "origin.json") == task["origin"]
            assert stamp(tree(base)) == task["input"]
            (base / ".cairn").mkdir()
            (base / ".cairn/project.yaml").write_text(
                '{"project_id":"django","policy_version":1}'
            )
        with ThreadPoolExecutor(max_workers=2) as pool:
            slots = list(pool.map(lambda job: replay(out, job, env), f["order"]))
        assert slots == [j["slot"] for j in f["order"]]
        print(
            "Identical offline Django outcomes and verdicts", len(slots), "of", len(f["order"])
        )


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] != ["--offline"]:
        sys.exit("Use --offline with assertions enabled")
    main()
