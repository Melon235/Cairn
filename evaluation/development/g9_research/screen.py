"""Screen trusted local AtlasRAG snapshots. No solver, memory, or formal G9 score."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args])


def full_id(repo, ref):
    return git(repo, "rev-parse", "--verify", ref).decode().strip()


def validate(repo, cases):
    old = {
        task[field]
        for name, fields in (
            ("pilot/tasks.json", ["before"]),
            ("pilot/oracle.json", ["after"]),
            ("development/tasks.json", ["start", "checks_at"]),
        )
        for task in json.loads((HERE.parents[1] / name).read_text())
        for field in fields
    }
    old.update(
        {
            "57f3b01f2ab579cb03dba312f4f898467e12519e",
            "6ffab315def59973f47015f742ff4c133af7eec2",
            "deda9190451ad1148e05e34171f3bc50ef80869c",
        }
    )
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("missing or duplicate scenarios")
    used = set()
    for case in cases:
        start, ref, prior = (case[k] for k in ("start", "reference", "history"))
        if (
            not re.fullmatch(r"[DXRHL][0-9]{2}", case["id"])
            or not all(re.fullmatch(r"[a-f0-9]{40}", rev) for rev in (start, ref, prior))
            or full_id(repo, ref) != ref
            or full_id(repo, ref + "^") != start
            or start == prior
            or git(repo, "merge-base", start, prior).decode().strip() != prior
            or full_id(repo, f"{prior}:{case['history_file']}") != case["history_blob"]
            or {start, ref} & (old | used)
        ):
            raise ValueError(f"invalid ancestry or reused case {case['id']}")
        used.update((start, ref))
        changed = git(repo, "diff", "--name-only", start, ref).decode().splitlines()
        if not case["reference_files"] or not set(case["reference_files"]) <= set(changed):
            raise ValueError("reference files must be changed in the selected revision")
        for name in case["reference_files"]:
            if not name.startswith(("src/atlasrag/", "benchmarks/")) or not name.endswith(
                ".py"
            ):
                raise ValueError(name)
        for name in case["selectors"]:
            if (
                not name.startswith("tests/")
                or not name.endswith(".py")
                or ".." in Path(name).parts
            ):
                raise ValueError(name)


def probe(args, case, side, files, sources=None):
    name = case["id"] + "-" + side
    log = args.out / (name + ".log")
    xml = args.out / (name + ".xml")
    keys = [f"{path}::{test}" for path, tests in case["selectors"].items() for test in tests]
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
        *keys,
    ]
    with tempfile.TemporaryDirectory(dir=args.out) as scratch:
        root = Path(scratch)
        checkout = root / "tree"
        checkout.mkdir()
        subprocess.run(
            ["tar", "-xf", "-", "-C", checkout],
            input=git(args.repo, "archive", case["start" if sources else side]),
            check=True,
        )
        for rel, data in {**files, **(sources or {})}.items():
            dest = checkout / rel
            if not dest.resolve().is_relative_to(checkout) or dest.is_symlink():
                raise ValueError(rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        env = dict(
            PATH=f"{args.python.parent}:/usr/bin:/bin",
            HOME=scratch,
            LANG="C.UTF-8",
            TMPDIR=scratch,
            PYTHONPATH=f"{checkout}/src:{checkout}/tests:{checkout}",
            PYTHONHASHSEED="0",
            PYTHONNOUSERSITE="1",
            PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
            HF_HUB_OFFLINE="1",
            UV_OFFLINE="1",
        )
        with log.open("xb") as stream:
            try:
                rc = subprocess.run(
                    command,
                    cwd=checkout,
                    env=env,
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    timeout=60,
                ).returncode
            except subprocess.TimeoutExpired:
                rc = 124
    cases = {}
    if xml.exists():
        for item in ET.parse(xml).iter("testcase"):
            key = item.attrib["classname"] + "::" + item.attrib["name"]
            if key in cases:
                raise ValueError(key)
            cases[key] = next(
                (k for k in ("error", "skipped", "failure") if item.find(k) is not None),
                "passed",
            )
    return dict(
        exit=rc,
        command=command,
        log_sha256=hashlib.sha256(log.read_bytes()).hexdigest(),
        outcomes=cases,
    )


def screen(args, case):
    # Two historical test modules cannot be used as-is. One imports a private
    # helper absent at the start. The other needs the new fixture API even to
    # test old behavior. Exercise public output on the same data on both sides.
    local = {
        "tests/stage9/test_g9_partition.py": "partition.py",
        "tests/stage9/test_g9_diagnostic.py": "diagnostic.py",
    }
    files = {
        k: (HERE / "probes" / local[k]).read_bytes()
        if k in local
        else git(args.repo, "show", f"{case['reference']}:{k}")
        for k in case["selectors"]
    }
    before, after = (probe(args, case, side, files) for side in ("start", "reference"))
    # Do not rely on unrelated changes or updated fixtures in a large historical commit.
    sources = {
        k: git(args.repo, "show", f"{case['reference']}:{k}") for k in case["reference_files"]
    }
    isolated = probe(args, case, "source_only", files, sources)
    start = before["outcomes"]
    ref = after["outcomes"]
    expected = {
        Path(k).stem + "::" + method
        for k, methods in case["selectors"].items()
        for method in methods
    }
    found = {key.split("[")[0].split(".")[-1] for key in start}
    complete = bool(
        start
        and expected == found
        and start.keys() == ref.keys()
        and set(start.values()) <= {"passed", "failure"}
        and set(ref.values()) == {"passed"}
        and before["exit"] == int("failure" in start.values())
        and after["exit"] == 0
        and isolated["exit"] == 0
        and isolated["outcomes"] == ref
    )
    row = dict(
        id=case["id"],
        start=case["start"],
        reference=case["reference"],
        history_file_changed=full_id(args.repo, case["start"] + ":" + case["history_file"])
        != case["history_blob"],
        selectors_sha256=hashlib.sha256(
            json.dumps(case["selectors"], sort_keys=True).encode()
        ).hexdigest(),
        files_sha256={key: hashlib.sha256(data).hexdigest() for key, data in files.items()},
        reference_files_sha256={
            key: hashlib.sha256(data).hexdigest() for key, data in sources.items()
        },
        start_exit=before["exit"],
        reference_exit=after["exit"],
        source_only_exit=isolated["exit"],
        complete=complete,
        fail_to_pass=list(start.values()).count("failure") if complete else None,
        pass_to_pass=list(start.values()).count("passed") if complete else None,
        log_sha256={
            key: item["log_sha256"]
            for key, item in (
                ("start", before),
                ("reference", after),
                ("source_only", isolated),
            )
        },
    )
    (args.out / (case["id"] + ".json")).write_text(
        json.dumps(dict(start=before, reference=after, source_only=isolated), indent=2) + "\n"
    )
    print(
        row["id"],
        row["start_exit"],
        row["reference_exit"],
        row["source_only_exit"],
        row["fail_to_pass"],
        row["pass_to_pass"],
        flush=True,
    )
    return row


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--repo", required=True, type=Path)
    cli.add_argument("--python", required=True, type=Path)
    cli.add_argument("--out", required=True, type=Path)
    args = cli.parse_args()
    args.python = args.python.absolute()
    args.out = args.out.resolve()
    os.umask(0o077)
    cases = json.loads((HERE / "candidates.json").read_text())
    validate(args.repo, cases)
    args.out.mkdir(parents=True)
    rows = [screen(args, case) for case in cases]
    (args.out / "observations.jsonl").write_text(
        "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)
    )
    return (
        0
        if all(row["complete"] and row["fail_to_pass"] and row["pass_to_pass"] for row in rows)
        else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())
