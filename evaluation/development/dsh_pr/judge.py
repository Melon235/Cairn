"""Isolated reference calibration and behavioral adjudication. Never import submitted code on host."""

import ast
import os
import secrets
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from runtime import G, R, W, copy_base, docker, git, read, sha, stop, write

CASES = read(G / "cases.json")


def overlay(repo, o, root):
    """Materialize only the upstream files affected by this PR in the given subtree."""
    if root == "tests" and str(o["pr"]) == "22025":
        (repo / "tests/async/test_cleanup_contract.py").write_bytes(
            (G / "boundaries.py").read_bytes()
        )
    files = git(
        R, "diff", "--name-only", "--no-renames", "-z", o["start"], o["merged"], "--", root
    )
    for name in files.split(b"\x00")[:-1]:
        rel = name.decode()
        assert rel.startswith(root + "/") and ".." not in rel.split("/")
        dest = repo / rel
        assert dest.resolve().is_relative_to(repo) and not dest.is_symlink()
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes(git(R, "show", o["merged"] + ":" + rel))


def replace(path, a, b):
    src = path.read_text()
    assert src.count(a) == 1, a
    path.write_text(src.replace(a, b))


def fault(q, label, repo, o):
    assert label in CASES[q]["faults"]
    if q == "22025":
        rel = {
            "response": "http/response",
            "page": "core/paginator",
            "gzip": "utils/text",
            "client": "test/client",
        }[label]
        file = repo / "django" / (rel + ".py")
        file.write_bytes(git(R, "show", o["start"] + ":django/" + rel + ".py"))
    elif q == "22040":
        file = repo / "django/db/models/sql/query.py"
        a, b = {
            "mixed": (
                "if condition.rhs_contains_none:",
                "if condition.rhs_contains_none and (current_negated or not condition.rhs):",
            ),
            "positive_join": ("else condition.rhs_contains_none\n", "else False\n"),
            "negative_join": ("not condition.rhs_contains_none\n", "True\n"),
        }[label]
        replace(file, a, b)
    elif q == "22177":
        file = repo / "django/db/models/query_utils.py"
        a, b = {
            "overwrite": ("attname not in i.__dict__ and i._is_pk_set()", "i._is_pk_set()"),
            "missing_peer": ("if instance.pk in value_by_pk:", "if instance._is_pk_set():"),
            "missing_self": (
                "raise instance._meta.model.DoesNotExist(msg)",
                "raise KeyError(field_name)",
            ),
        }[label]
        replace(file, a, b)
    elif q == "22331":
        file = repo / "django/dispatch/dispatcher.py"
        old = git(R, "show", o["start"] + ":django/dispatch/dispatcher.py").decode()

        def method(text):
            target = next(
                c
                for c in ast.parse(text).body
                if isinstance(c, ast.ClassDef) and c.name == "Signal"
            )
            f = next(m for m in target.body if getattr(m, "name", None) == label)
            return "".join(text.splitlines(True)[f.lineno - 1 : f.end_lineno])

        current = file.read_text()
        file.write_text(
            old.split("class Signal:")[0]
            + "class Signal:"
            + current.split("class Signal:")[1].replace(method(current), method(old))
        )
    else:
        raise ValueError(q)
    ast.parse(file.read_bytes())
    return {"path": file.relative_to(repo).as_posix(), "sha256": sha(file.read_bytes())}


def observe(repo, labels, *, diagnostics=False):
    name = "cairn-judge-" + secrets.token_hex(6)
    argv = docker(repo, [(G / "observe.py", "/observe.py")], name=name)
    argv += [
        "python",
        "-I",
        "-B",
        "/observe.py",
        "--parallel",
        "1",
        "--verbosity",
        "0",
        *labels,
    ]
    try:
        run = subprocess.run(argv, capture_output=True, timeout=150)
    except subprocess.TimeoutExpired:
        stop(name)
        return dict(exit=124, events={}, issues={}, passed=0)
    data = [line for line in run.stdout.splitlines() if line.startswith(b"@@observed@@")]
    import json

    events = json.loads(data[0].removeprefix(b"@@observed@@")) if len(data) == 1 else {}
    issues = {k: v for k, v in events.items() if v not in ("pass", "skip", "expected")}
    if diagnostics and run.returncode and (not events or not issues):
        print(
            "calibration diagnostic",
            labels,
            run.stderr.decode(errors="replace")[-760:],
            flush=True,
        )
    return dict(
        exit=run.returncode,
        events=events,
        issues=issues,
        passed=sum(x == "pass" for x in events.values()),
    )


def temp():
    (W / "judging").mkdir(exist_ok=True)
    return tempfile.TemporaryDirectory(dir=W / "judging")


def control(pair):
    q, kind = pair
    spec = CASES[q]
    with temp() as tmp:
        repo = Path(tmp) / "src"
        o = copy_base(q, repo)
        result = {}
        variant = kind in spec["faults"]
        if kind in ("ref", "ref_old") or variant:
            overlay(repo, o, "django")
        if variant:
            result["fault"] = fault(q, kind, repo, o)
        if kind in ("ref", "bug") or variant:
            overlay(repo, o, "tests")
        labels = spec["target"] if variant else spec["suites"]
        verdict = observe(repo, labels, diagnostics=True)
        result.update(verdict)
        if variant:
            # Also verify the original visible tests cannot already detect the isolated defect.
            diff = git(R, "diff", "--name-only", "-z", o["start"], o["merged"], "--", "tests")
            for name in diff.split(b"\x00")[:-1]:
                file = repo / name.decode()
                base = W / "cases" / q / "base" / name.decode()
                if base.exists():
                    file.write_bytes(base.read_bytes())
                else:
                    file.unlink()
            result["old"] = observe(repo, labels, diagnostics=True)
        write(W / "calibration" / q / (kind + ".json"), result)
        print(
            q,
            kind,
            verdict["exit"],
            verdict["passed"],
            str(verdict["issues"])[:320],
            "visible",
            str(result.get("old", {}).get("issues", {}))[:200],
            flush=True,
        )


def calibrate(tasks):
    for q in tasks:
        (W / "calibration" / q).mkdir(parents=True, exist_ok=True)
    work = [(q, k) for k in ("base", "ref", "bug", "ref_old") for q in tasks]
    work += [(q, v) for q in tasks for v in CASES[q]["faults"]]
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(control, work))


if __name__ == "__main__":
    os.umask(0o077)
    calibrate(sys.argv[1:] or list(CASES))
