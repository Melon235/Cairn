"""Run the frozen local checks against a historical source patch, once per delivery."""

import argparse
import ast
import hashlib
import json
import os
import re
import signal
import subprocess
import tempfile
import time
from pathlib import Path


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args])


def score(item, repo, tools, out, patch):
    start = item["start"]
    end = item["checks_at"]
    out.mkdir(parents=True)
    (out / "src.patch").write_bytes(patch)
    with tempfile.TemporaryDirectory(prefix="checkout-", dir=out) as tmp:
        base = Path(tmp)
        subprocess.run(
            ["tar", "-xf", "-", "-C", base], input=git(repo, "archive", start), check=True
        )
        env = {
            "PATH": str(tools) + ":/usr/bin:/bin",
            "HOME": tmp,
            "LANG": "C.UTF-8",
            "PYTHONPATH": f"{base}/src:{base}/tests:{base}",
            "PYTHONDONTWRITEBYTECODE": "1",
            "HF_HUB_OFFLINE": "1",
            "UV_OFFLINE": "1",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        }
        # Apply source edits before installing the frozen checks. Both the
        # reference and a delivery must consist solely of source paths.
        changed = []
        if patch:
            names = subprocess.check_output(
                ["git", "apply", "--numstat", "-z", "-"], input=patch, cwd=base, env=env
            )
            changed = [
                entry.split(b"\t", 2)[-1].decode() for entry in names.split(b"\0") if entry
            ]
            if not changed or any(not path.startswith("src/") for path in changed):
                raise ValueError("Expected a source-only patch without renames")
            subprocess.run(
                ["git", "apply", "--whitespace=nowarn", "-"],
                cwd=base,
                env=env,
                input=patch,
                check=True,
            )
        files = []
        for name in item["files"]:
            if item["task"] == 27:
                files.append("src/atlasrag/" + name)
                continue
            path = "tests/" + name
            check = git(repo, "show", end + ":" + path)
            if item["task"] == 21:
                # This symbol is used only in a different test (added after this task).
                unused = b"    clear_stale_server_discovery_under_lock,\n"
                assert check.count(unused) == 1
                check = check.replace(unused, b"")
            (base / path).write_bytes(check)
            files.append(path)
        actual = item["task"]
        if actual == 27:
            path = files[0]
            cmd = [tools / "ruff", "format", "--check", path]
            eq = ast.dump(ast.parse(git(repo, "show", start + ":" + path))) == ast.dump(
                ast.parse((base / path).read_bytes())
            )
        elif actual in (23, 24):
            cmd = ["node", "--test", "--test-name-pattern=" + item["select"], *files]
        else:
            cmd = [
                tools / "python",
                "-m",
                "pytest",
                "-p",
                "pytest_asyncio.plugin",
                "-q",
                *files,
                "-k",
                item["select"],
            ]
        t0 = time.monotonic()
        # Stop the isolated test process group, including a hung Node runner.
        with subprocess.Popen(
            cmd,
            cwd=base,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        ) as proc:
            try:
                data, _ = proc.communicate(timeout=120)
                code = proc.returncode
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                data, _ = proc.communicate()
                code = 124
        duration = round(time.monotonic() - t0, 3)
        (out / "check.log").write_bytes(data)
        if actual == 27:
            passed = int(code == 0 and eq and changed == files)
            skipped = 0
        elif actual in (23, 24):
            ok = re.search(rb"# pass (\d+)", data)
            passed = int(ok[1]) if ok else 0
            skip = re.search(rb"# skipped (\d+)", data)
            skipped = int(skip[1]) if skip else 0
        else:
            ok = re.search(rb"(\d+) passed", data)
            passed = int(ok[1]) if ok else 0
            skip = re.search(rb"(\d+) skipped", data)
            skipped = int(skip[1]) if skip else 0
        result = dict(
            task=actual,
            start=start,
            checks_at=end,
            cmd=list(map(str, cmd)),
            patch_sha256=hashlib.sha256(patch).hexdigest(),
            seconds=duration,
            exit=code,
            changed=changed,
            passed=passed,
            skipped=skipped,
            ok=bool(patch and code == 0 and passed and not skipped),
        )
        (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        print(actual, code, passed, skipped, result["ok"], duration, flush=True)
        return result["ok"]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("role", choices=("reference", "start", "submission"))
    p.add_argument("repo", type=Path)
    p.add_argument("tools", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--tasks", type=Path, default=Path(__file__).with_name("tasks.json"))
    p.add_argument("--case", type=int, action="append")
    p.add_argument("--patch", type=Path)
    args = p.parse_args()
    if (
        hashlib.sha256(args.tasks.read_bytes()).hexdigest()
        != "3ce46eea802378eb39ef6e9b3b453f61371bca52f7cfe6add553b9c95f191233"
    ):
        p.error("Use the frozen task manifest")
    selected = [
        i for i in json.loads(args.tasks.read_text()) if not args.case or i["task"] in args.case
    ]
    if not selected or (args.role == "submission" and (len(selected) != 1 or not args.patch)):
        p.error("Submissions require a single case and --patch")
    results = []
    for item in selected:
        if args.role == "reference":
            diff = git(
                args.repo,
                "diff",
                "--binary",
                "--no-renames",
                item["start"],
                item["checks_at"],
                "--",
                "src",
            )
        elif args.role == "submission":
            diff = args.patch.read_bytes()
        else:
            diff = b""
        results.append(
            score(
                item,
                args.repo.resolve(),
                args.tools.resolve(),
                (args.out / str(item["task"])).resolve(),
                diff,
            )
        )
    if args.role != "start" and not all(results):
        raise SystemExit(1)
