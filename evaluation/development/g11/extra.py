"""Replay a trusted delivery's added tests on two clean exports. Not a primary grade."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from material import BRIEFS, CASES, screen


def run(args, name, record, overlay, *, reference=None):
    sealed = (args.submission / "delivery.json").read_bytes()
    if record != json.loads(sealed):
        raise ValueError("Submission changed before replay")
    submission = hashlib.sha256(sealed).hexdigest()
    tests = sorted(record["tests"])
    if not tests:
        return dict(submission=submission, exit=None, outcomes={}, command=[], xml_sha256=None)
    log = args.out / (name + ".log")
    xml = args.out / (name + ".xml")
    with tempfile.TemporaryDirectory(dir=args.out) as tmp:
        repo = Path(tmp) / "repo"
        repo.mkdir()
        subprocess.run(
            ["tar", "-xf", "-", "-C", repo],
            input=screen.git(args.repo, "archive", record["start"]),
            check=True,
        )
        for rel, digest in overlay.items():
            path = args.submission / "files" / rel
            dest = repo / rel
            area = BRIEFS[record["case"]]["area"] + "/"
            assert path.resolve() == path and dest.resolve() == dest
            assert dest.is_relative_to(repo) and rel.endswith(".py")
            if rel in tests:
                assert rel.startswith("tests/") and dest.name.startswith("test_")
                assert not dest.exists()
            else:
                assert rel.startswith(area)
            data = path.read_bytes()
            assert hashlib.sha256(data).hexdigest() == digest == record["files"][rel]
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        for rel, data in (reference or {}).items():
            dest = repo / rel
            assert rel.startswith(BRIEFS[record["case"]]["area"] + "/")
            assert rel.endswith(".py") and rel not in overlay
            assert dest.resolve() == dest and dest.is_relative_to(repo)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        env = dict(
            PATH=f"{args.python.parent}:/usr/bin:/bin",
            HOME=tmp,
            LANG="C.UTF-8",
            TMPDIR=tmp,
            PYTHONPATH=f"{repo}/src:{repo}/tests:{repo}",
            PYTHONHASHSEED="0",
            PYTHONNOUSERSITE="1",
            PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
            HF_HUB_OFFLINE="1",
            UV_OFFLINE="1",
            CUDA_VISIBLE_DEVICES="",
        )
        command = [
            str(args.python),
            "-B",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-p",
            "pytest_asyncio.plugin",
            "--tb=short",
            f"--junitxml={xml}",
            *tests,
        ]
        with log.open("xb") as output:
            try:
                exit_code = subprocess.run(
                    command,
                    cwd=repo,
                    env=env,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    timeout=75,
                ).returncode
            except subprocess.TimeoutExpired:
                exit_code = 124
    outcomes = {}
    if xml.exists() and exit_code != 124:
        for item in ET.parse(xml).iter("testcase"):
            key = item.attrib.get("classname", "") + "::" + item.attrib["name"]
            flags = (k for k in ("error", "skipped", "failure") if item.find(k) is not None)
            outcomes[key] = next(flags, "passed") if key not in outcomes else "duplicate"
    return dict(
        exit=exit_code,
        command=command,
        outcomes=outcomes,
        submission=submission,
        log_sha256=hashlib.sha256(log.read_bytes()).hexdigest(),
        xml_sha256=hashlib.sha256(xml.read_bytes()).hexdigest() if xml.is_file() else None,
    )


def main():
    assert __debug__
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("python", "repo", "out", "submission"):
        p.add_argument("--" + name, type=Path, required=True)
    a = p.parse_args()
    a.repo = a.repo.resolve()
    a.python = a.python.absolute()
    a.out = a.out.resolve()
    a.submission = a.submission.resolve()
    a.out.mkdir(parents=True)
    record = json.loads((a.submission / "delivery.json").read_bytes())
    assert record["start"] == CASES[record["case"]]["start"]
    state = {
        "start": run(a, "start", record, record["tests"]),
        "candidate": run(a, "candidate", record, {**record["tests"], **record["production"]}),
    }
    with (a.out / "extra.json").open("x") as f:
        json.dump(state, f, ensure_ascii=False, sort_keys=True, indent=2)
        f.write("\n")
    for label, detail in state.items():
        print(record["case"], label, detail["exit"], len(detail["outcomes"]))


if __name__ == "__main__":
    main()
