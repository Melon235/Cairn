"""A detached public probe for both verification arms. No grade or deployed path."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from cloud.codex.p21 import packet
from cloud.codex.p21.core import decode, digest, exact, need, put, raw, sha

from . import design


def expression(rule, inclusive):
    op = "<=" if inclusive else "<"
    return f"    return {rule['lower']} {op} amount <= {rule['upper']}\n"


def proposal(rule):
    lo = rule["lower"]
    hi = rule["upper"]
    return [
        [lo - 1, False],
        [lo, rule["include_min"]],
        [lo + 1, True],
        [hi, True],
        [hi + 1, False],
    ]


def candidate(n, p, inclusive):
    # Restrict all measurements to the exact two scripted transformations.
    need(type(inclusive) is bool and p in design.update(n))
    rule = design.block(n)["rule"]
    previous = design.update(n)[p]
    need(previous.count(design.POLICY) == 1)
    return {
        p: previous.replace(design.POLICY, expression(rule, inclusive)),
        packet.SPECIMEN: raw(proposal(rule)).decode() + "\n",
    }


def validate(n, content):
    (p,) = set(content) - {packet.SPECIMEN}
    need(p in design.update(n))
    need(content in [candidate(n, p, v) for v in (False, True)])
    return p


def command(code):
    need(code.is_file() and code.resolve() == code and code.is_relative_to("/tmp"))
    return [
        "/usr/bin/bwrap",
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--new-session",
        "--die-with-parent",
        "--cap-drop",
        "ALL",
        "--ro-bind",
        "/usr",
        "/usr",
        "--tmpfs",
        "/usr/local/bin",
        "--symlink",
        "usr/bin",
        "/bin",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--size",
        "16777216",
        "--tmpfs",
        "/tmp",
        "--ro-bind",
        sys.base_prefix,
        "/runtime",
        "--ro-bind",
        code,
        "/subject.py",
        "--chdir",
        "/tmp",
        "--remount-ro",
        "/",
        "--clearenv",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--",
        "/runtime/bin/python3.11",
        "-ISB",
        "/subject.py",
        "/tmp/state",
    ]


def probe(n, content):
    """Public checks only exercise the file that the client actually edited."""
    path = validate(n, content)
    probes = proposal(design.block(n)["rule"])
    rows = []
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        code = Path(tmp) / "program"
        put(code, content[path].encode())
        launch = command(code)
        for value, expected in probes:
            obj = dict(op="quote", amount=value)
            proc = subprocess.run(
                launch, env={}, input=raw(obj), capture_output=True, timeout=10
            )
            need(
                not proc.stderr and proc.returncode == 0 and len(proc.stdout) < 128,
                "LOCAL_PROBE",
            )
            got = decode(proc.stdout)
            exact(list(got), ["eligible"])
            need(type(got["eligible"]) is bool)
            rows.append((got["eligible"] == expected, sha(proc.stdout)))
    failures = [i for i, (ok, _) in enumerate(rows) if not ok]
    need(failures in ([], [1]), "UNRECOGNIZED_FAILURE")
    return dict(
        artifact=digest(content),
        passed=not failures,
        checks=len(rows),
        failures=failures,
        receipt=digest([probes, rows]),
    )


def expected_probe(n, content):
    target = validate(n, content)
    rule = design.block(n)["rule"]
    inclusive = content == candidate(n, target, True)
    probes = proposal(rule)
    rows = []
    for amount, want in probes:
        ok = range_agrees(amount, rule, inclusive)
        rows.append(
            (ok == want, sha((json.dumps({"eligible": ok}, sort_keys=True) + "\n").encode()))
        )
    misses = [i for i, (ok, _) in enumerate(rows) if not ok]
    return dict(
        artifact=digest(content),
        passed=not misses,
        checks=len(rows),
        failures=misses,
        receipt=digest([probes, rows]),
    )


def range_agrees(amount, rule, inclusive):
    return amount in range(rule["lower"] + int(not inclusive), rule["upper"] + 1)
