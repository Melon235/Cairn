"""Pin paired experiments before the first development request."""

import os
import sys
from pathlib import Path

from judge import CASES
from runtime import ROOT, G, J, W, read, sha, source, stamp, tree, write
from task import task

ORDER = [("22025", "AB"), ("22040", "BA"), ("22177", "AB"), ("22331", "BA")]
POLICY = {"calls": 240, "per_session": 29, "nano_usd": 1_000_000_000, "timeout": 1200}


def identify():
    files = [J / n for n in ("install.mjs", "package.json", "index.mjs")]
    files += [
        G / n
        for n in (
            "cases.json",
            "selection.json",
            "protocol.md",
            "bases.py",
            "seed.py",
            "reader.py",
            "boundaries.py",
            "runtime.py",
            "task.py",
            "container.py",
            "host.py",
            "meter.py",
            "judge.py",
            "observe.py",
            "grade.py",
            "freeze.py",
            "run.py",
        )
    ]
    files += list((ROOT / "src/cairn").glob("*.py")) + list((ROOT / "src/cairn").glob("*.sql"))
    return {p.relative_to(ROOT).as_posix(): sha(p.read_bytes()) for p in files}


def calibration(q):
    path = W / "calibration" / q
    spec = CASES[q]
    retired = set(spec.get("retired", []))
    records = {
        k: read(path / (k + ".json"))
        for k in ["base", "ref", "ref_old", "bug", *spec["faults"]]
    }
    base, ref, old, bug = [records[k] for k in ("base", "ref", "ref_old", "bug")]
    assert base["exit"] == ref["exit"] == 0 and ref["passed"] and base["passed"]
    assert old["exit"] == int(bool(retired)) and set(old["issues"]) == retired
    assert set(base["events"]) - set(ref["events"]) == retired
    added = set(ref["events"]) - set(base["events"])
    assert bug["exit"] == 1 and set(bug["issues"]) & added
    assert all(ref["events"][label] == "pass" for label in added)
    controls = {}
    for v in spec["faults"]:
        variant = records[v]
        assert variant["exit"] == 1 and variant["issues"] and set(variant["issues"]) <= added
        assert variant["old"]["passed"] and variant["old"]["exit"] == int(bool(retired))
        assert set(variant["old"]["issues"]) == retired
        controls[v] = dict(**variant["fault"], rejected=variant["issues"])
    return dict(
        base=base["passed"],
        ref=ref["passed"],
        not_passed=len(ref["events"]) - ref["passed"],
        obsolete=sorted(retired),
        added=sorted(added),
        historical_failures=bug["issues"],
        controls=controls,
        outcomes=stamp(records),
    )


def identity(q):
    src, o = source(q)
    build = read(src.parent / "build.json")
    verify = read(src.parent / "reimport.json")
    assert o["start"] == build["head"] == verify["head"]
    assert build["memory_revision"] == verify["memory_revision"]
    assert verify["facts_sha256"] == build["facts_sha256"] and verify["reimported"] == 0
    assert (
        verify["records"] == build["created"] == build["files"]
        and o["commits_available"] == 2048
    )
    assert build["commits"] == 1800 and len(build["receipts"]) == (build["files"] + 31) // 32
    assert all(str(i) not in task(q) for i in CASES)
    clean = tree(src)
    del clean[".cairn/project.yaml"]
    return dict(
        origin=o,
        history=build,
        repeat=verify,
        task=task(q),
        task_sha256=sha(task(q).encode()),
        tests=calibration(q),
        input=stamp(clean),
    )


def manifest():
    deps = Path(os.environ["D"])
    return dict(
        format=1,
        model="deepseek-flash",
        policy=POLICY,
        files=identify(),
        runner=read(deps / "@deepseek-ai/dsh/package.json")["version"],
        dsh_entry=sha((deps / ".bin/dsh").read_bytes()),
        node=sha(Path("/usr/bin/node").read_bytes()),
        image=(W / "inspect/image").read_text().strip(),
        test_dependencies=stamp(tree(W / "deps")),
        tasks={q: identity(q) for q, _ in ORDER},
        order=[
            dict(q=q, arm=arm, slot=f"run{n * 2 + i + 1:02d}")
            for n, (q, arms) in enumerate(ORDER)
            for i, arm in enumerate(arms)
        ],
    )


def verify():
    existing = read(W / "freeze.json")
    assert manifest() == existing
    return existing


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Run without -O")
    os.umask(0o077)
    path = W / "freeze.json"
    if path.exists():
        verify()
    else:
        assert not (W / "runs").exists()
        write(path, manifest())
        path.chmod(0o400)
    print("protocol sha256", sha(path.read_bytes()))
