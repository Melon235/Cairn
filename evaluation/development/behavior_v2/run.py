"""Check a trusted AtlasRAG revision or historical source patch in a fresh export.

Linux only. The output directory must be new. This never imports the old judge
or writes a result to its tables. Use an offline test venv without AtlasRAG.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent


def sha(data):
    return hashlib.sha256(data).hexdigest()


def execute(name, command, env, repo, out):
    with subprocess.Popen(
        command,
        cwd=repo,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    ) as proc:
        try:
            log, _ = proc.communicate(timeout=50 if name == "browser" else 20)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            log, _ = proc.communicate()
            code = 124
    (out / f"{name}.log").write_bytes(log)
    return dict(name=name, command=command, exit=code, log_sha256=sha(log)), log


def pytest_cases(args, repo, env, name, stage, count):
    target = f"tests/stage{stage}/test_cairn_g7.py"
    shutil.copyfile(HERE / ("network.py" if name == "browser" else name + ".py"), repo / target)
    xml = args.out / f"{name}.xml"
    command = [
        str(args.python),
        "-B",
        "-m",
        "pytest",
        "-p",
        "pytest_asyncio.plugin",
        "-qs",
        f"--junitxml={xml}",
        target,
    ]
    info, _ = execute(name, command, env, repo, args.out)
    cases = {}
    if xml.is_file():
        for case in ET.parse(xml).iter("testcase"):
            cases[case.attrib["name"]] = next(
                (tag for tag in ("skipped", "error", "failure") if case.find(tag) is not None),
                "passed",
            )
    return dict(
        info,
        cases=cases,
        passed=info["exit"] == 0
        and len(cases) == count
        and all(c == "passed" for c in cases.values()),
    )


def check(args, repo, env):
    if args.case == 12:
        yield pytest_cases(args, repo, env, "pool", 10, 7)
    elif args.case == 21:
        yield pytest_cases(args, repo, env, "ownership", 11, 7)
    else:
        harness = repo / "tests/stage12/web_client.test.mjs"
        with harness.open("ab") as stream:
            stream.write((HERE / "body.mjs").read_bytes())
        for status in (201, 503):
            name = f"native-{status}"
            command = [
                "node",
                "--test",
                "--experimental-test-isolation=none",
                f"--test-name-pattern=^G7 native {status}$",
                str(harness.relative_to(repo)),
            ]
            info, log = execute(name, command, env, repo, args.out)
            passed = (
                info["exit"] == 0
                and f"ok 1 - G7 native {status}".encode() in log
                and (b"# pass 1\n" in log and b"# skipped 0\n" in log)
            )
            yield dict(info, passed=passed)
        yield pytest_cases(args, repo, env, "browser", 12, 2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--commit", required=True, help="Full trusted, local Git commit ID")
    parser.add_argument("--case", type=int, choices=(12, 21, 24), required=True)
    parser.add_argument("--python", type=Path, required=True, help="AtlasRAG test interpreter")
    parser.add_argument("--patch", type=Path, help="Optional trusted, source-only patch")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch("[a-f0-9]{40}", args.commit):
        parser.error("expected full commit")
    args.out = args.out.resolve()
    args.python = args.python.absolute()
    os.umask(0o077)
    args.out.mkdir(parents=True)
    patch = args.patch.read_bytes() if args.patch else b""
    if args.patch and not patch:
        parser.error("empty patch")
    with tempfile.TemporaryDirectory(dir=args.out) as tmp:
        root = Path(tmp)
        repo = root / "export"
        repo.mkdir()
        env = dict(
            PATH=f"{args.python.parent}:/usr/bin:/bin",
            HOME=tmp,
            LANG="C.UTF-8",
            PYTHONPATH=f"{repo}/src:{repo}/tests:{repo}",
            PYTHONNOUSERSITE="1",
            PYTHONDONTWRITEBYTECODE="1",
            PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
            UV_OFFLINE="1",
            HF_HUB_OFFLINE="1",
        )
        if args.case == 24:
            for key in ("PLAYWRIGHT_BROWSERS_PATH", "LD_LIBRARY_PATH"):
                if key in os.environ:
                    env[key] = os.environ[key]
        data = subprocess.check_output(["git", "-C", args.repo, "archive", args.commit])
        subprocess.run(["tar", "-xf", "-", "-C", repo], input=data, check=True)
        if patch:
            paths = (
                subprocess.check_output(
                    ["git", "apply", "--numstat", "-z", "-"], input=patch, cwd=repo, env=env
                )
                .rstrip(b"\0")
                .split(b"\0")
            )
            if not all(p.split(b"\t", 2)[-1].startswith(b"src/") for p in paths):
                parser.error("the patch must change only production source")
            subprocess.run(
                ["git", "apply", "-"],
                input=patch,
                cwd=repo,
                env=env,
                check=True,
            )
        result = dict(
            protocol="behavior-v2",
            case=args.case,
            commit=args.commit,
            patch_sha256=sha(patch) if patch else None,
            checks=list(check(args, repo, env)),
        )
        result["passed"] = all(item["passed"] for item in result["checks"])
    (args.out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
