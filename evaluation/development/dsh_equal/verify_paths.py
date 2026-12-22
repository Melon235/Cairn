"""Post-run cross-check of the frozen labels and primary counts using Git names only.

No access to task patches, scoring modules, retrieval services or model providers.
Inputs must be the committed manifest, measurements and these projects' public histories.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

ARM = {"lexical": "L", "vector": "V", "atlas-required": "H"}
FROZEN = "e076b51888cc28a6ba8e8d44c5f550d7c38fc73157a24350f8d10f62f30e9a65"


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def git(repo, *args):
    return subprocess.check_output(
        [
            "git",
            "--no-pager",
            "-C",
            str(repo),
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "protocol.allow=never",
            *args,
        ],
        env={
            "PATH": "/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0",
        },
        stdin=subprocess.DEVNULL,
        timeout=90,
    )


def expected(repo, manifest, task):
    oid = task["commit"]
    assert re.fullmatch(r"[a-f0-9]{40}", oid)
    parent = git(repo, "rev-parse", oid + "^1").decode().strip()
    assert parent == task["parent"]
    subject, body = (
        git(repo, "log", "-1", "--format=%s%x00%b", oid).decode(errors="replace").split("\0", 1)
    )
    if subject.startswith("Merge pull request #"):
        assert re.match(r"Merge pull request #(\d+)\b", subject)[1] == str(task["pr"])
        title = next(s.strip() for s in body.splitlines() if s.strip())
    else:
        m = re.search(r"\s+\(#(\d+)\)\s*$", subject)
        assert m and m[1] == str(task["pr"])
        title = subject[: m.start()].strip()
    assert digest(title) == task["task_hash"]
    names = (
        git(
            repo,
            "diff",
            "--name-only",
            "--no-renames",
            "--no-ext-diff",
            "--no-textconv",
            "-z",
            parent,
            oid,
            "--",
        )
        .decode()
        .split("\0")
    )
    tests, impl = set(), set()
    for name in names:
        if not name.endswith(".py"):
            continue
        if name.startswith(manifest["tests"] + "/"):
            tests.add(name)
        elif name.startswith(manifest["source"] + "/"):
            parts = name[len(manifest["source"]) + 1 :].split("/")
            if set(parts[:-1]) & {"test", "tests", "testing"} or re.match(
                r"^(?:conftest\.py$|test_|.*_test\.py$)", parts[-1]
            ):
                tests.add(name)
            else:
                impl.add(name)
    assert (
        tests
        and len(tests) == task["test_count"]
        and digest(sorted(tests)) == task["tests_digest"]
    )
    assert 3 <= len(impl) <= 8
    assert task["stratum"] == ("3-4" if len(impl) < 5 else "5-8")
    return impl


def verify(folder, mirrors):
    raw = (folder / "selection.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == FROZEN
    projects = json.loads(raw)["projects"]
    final = json.loads((folder / "results.json").read_bytes())
    counts = {v: Counter() for v in ARM.values()}
    totals = Counter()
    for project in projects:
        name = project["project"]
        repo = mirrors / name
        timeline = json.loads((folder / "evidence" / (name + ".json")).read_bytes())["timing"]
        assert len(timeline) == 108
        chain = (
            git(repo, "rev-list", "--first-parent", "--max-count=2057", project["tip"])
            .decode()
            .splitlines()
        )
        distance = chain.index(project["base"])
        assert distance == project["attempts"][-1]["window"] and len(chain) > distance + 256
        entries = git(repo, "ls-tree", "-rz", project["base"]).split(b"\0")
        at_base = {
            s.split(b"\t", 1)[1].decode()
            for s in entries
            if s.startswith((b"100644 ", b"100755 "))
        }
        assert len(at_base) == project["tracked_files"]
        for task in project["cases"]:
            assert distance - chain.index(task["commit"]) == task["distance"] > 0
            paths = expected(repo, project, task)
            tokens = {s: digest([name, s])[:16] for s in paths}
            assert sorted(tokens.values()) == task["expected"]
            assert sorted(tokens[s] for s in paths - at_base) == task["absent"]
            totals.update(tasks=1, targets=len(paths), absent=len(paths - at_base))
            key = task["id"]
            cases = [c for c in final["cases"] if c["id"] == key]
            assert len(cases) == 1
            case = cases[0]
            assert case["targets"] == len(paths) and case["pr"] == task["pr"]
            task_log = [r for r in timeline if r["id"] == key]
            assert len(task_log) == 9
            sizes = [len(r["files"]) for r in task_log if r["phase"] == "size"]
            assert len(sizes) == 3 and case["limit"] == min(sizes)
            for mode, group in ARM.items():
                rows = [r for r in task_log if r["phase"] == "primary" and r["mode"] == mode]
                assert len(rows) == 1
                row = rows[0]
                shown = [f["path"] for f in row["files"]]
                assert case["modes"][group]["shown"] == shown
                assert len(set(shown)) == len(shown) == min(sizes)
                assert row["task_hash"] == task["task_hash"]
                assert 0 < row["json_bytes"] <= 3800 and 0 <= row["prompt_bytes"] <= 4096
                matches = [i for i, k in enumerate(shown) if k in tokens.values()]
                assert len(matches) == case["modes"][group]["hits"]
                counts[group].update(
                    hits=len(matches),
                    displayed=len(shown),
                    top1=matches.count(0),
                    top3=sum(i < 3 for i in matches),
                    top5=sum(i < 5 for i in matches),
                    any_hit=int(bool(matches)),
                    full_hit=int(len(matches) == len(paths)),
                    prompt_bytes=row["prompt_bytes"],
                    json_bytes=row["json_bytes"],
                )
    overall = final["overall"]
    for k, val in totals.items():
        assert overall[k] == val
    for group, data in counts.items():
        score = overall["modes"][group]
        assert all(score[k] == val for k, val in data.items())
        assert score["precision"] == round(data["hits"] / data["displayed"], 8)
        assert score["coverage"] == round(data["hits"] / totals["targets"], 8)
    return {"total": totals, "modes": counts}


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    parser.add_argument("mirrors", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.report, args.mirrors), sort_keys=True, indent=2))
