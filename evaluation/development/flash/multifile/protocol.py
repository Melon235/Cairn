"""Freeze assignments, scoring, preflight checks and both executable snapshots."""

import json
import re
from pathlib import Path

from ..pilot.billing import LIMIT, MODELS, RESERVE_PER_REQUEST, SESSION_RESERVE
from ..pilot.run import frozen_metadata
from ..pilot.tasks import MAX_OUTPUT, MAX_REQUESTS, SESSION_SECONDS, encode, sha
from ..versions import ROOT, release_files
from .ledger import MAX_STARTS, SCHEDULE
from .tasks import HERE, VERSIONS, manifest


def reviewed_files():
    pilot = HERE.parent / "pilot"
    expected = json.loads((pilot / "protocol.json").read_bytes())["sha256"]
    for name, digest in expected.items():
        if sha((pilot / name).read_bytes()) != digest:
            raise ValueError("A frozen pilot dependency has changed")
    files = [
        ROOT / "uv.lock",
        ROOT / "pyproject.toml",
        HERE.parent / "versions.py",
        ROOT / "tests/integration/dsh_multifile_case.py",
        ROOT / "tests/unit/test_multifile.py",
        *[pilot / name for name in expected],
        *[
            HERE / name
            for name in (
                "adapter.mjs",
                "transport.mjs",
                "fixtures.py",
                "tasks.py",
                "score.py",
                "host.py",
                "oracle.py",
                "checker.py",
                "ledger.py",
                "protocol.py",
                "run.py",
                "analysis.py",
                "PLAN.md",
                "manifest.json",
                "qualification.json",
            )
        ],
    ]
    return {str(path.relative_to(ROOT)): sha(path.read_bytes()) for path in files}


def hosts(dsh):
    root = dsh.resolve().parents[1]
    package = json.loads((root / "package.json").read_bytes())
    if not dsh.is_absolute() or (package["name"], package["version"]) != (
        "@deepseek-ai/dsh",
        "0.2.2-rc.1",
    ):
        raise ValueError("Unexpected dsh")
    modules = ("dsh", "dsh-llm", "dsh-llm-deepseek", "dsh-agent-loop", "dsh-tools")
    code = {
        str(f.relative_to(root.parent)): sha(f.read_bytes())
        for module in modules
        for f in (root.parent / module / "lib").rglob("*.js")
    }
    if not all(any(k.startswith(name + "/") for k in code) for name in modules):
        raise ValueError("Missing dsh runtime")
    return dict(
        package=package["name"],
        version=package["version"],
        files=len(code),
        sha256=sha(encode(code)),
    )


def fingerprint(commit):
    files = release_files(commit)
    return sha(encode({k: sha(data) for k, data in files.items()}))


def protocol(dsh):
    return dict(
        schema=1,
        sources=reviewed_files(),
        dsh=hosts(dsh),
        arms=VERSIONS,
        code={version: fingerprint(version) for version in set(VERSIONS.values())},
        provider="deepseek-official",
        model="deepseek-flash",
        responses=sorted(MODELS),
        thinking="disabled",
        retrieval="LOCAL_BM25",
        pricing=dict(
            verified_utc="2026-12-20",
            source="https://api-docs.deepseek.com/quick_start/pricing/",
            unit="nano-USD per token",
            peak=dict(hit=6, miss=300, output=1200),
            off_peak=dict(hit=3, miss=150, output=600),
        ),
        budget=dict(
            planned=len(SCHEDULE),
            starts=MAX_STARTS,
            usd_nano=LIMIT,
            held_per_session=SESSION_RESERVE,
            held_per_failure=RESERVE_PER_REQUEST,
            max_output=MAX_OUTPUT,
            requests=MAX_REQUESTS,
            seconds=SESSION_SECONDS,
        ),
    )


def qualification(rehearsal, oracle):
    text = Path(rehearsal).read_text()
    found = re.findall(r"^\.?FLOW (M\d\d) ([GAB]) (\d+)$", text, re.M)
    expected = [
        (q["id"], a, "4" if q["kind"] == "repair" else "3")
        for q in manifest()
        for a in q["order"]
    ]
    if found != expected or not re.search(r"^36 passed in ", text, re.M):
        raise ValueError("A complete 108-start synthetic rehearsal is required")
    references = [json.loads(x) for x in Path(oracle).read_bytes().splitlines()]
    for task, check in zip(manifest(), references, strict=True):
        if check["id"] != task["id"] or bool(check["original"]) != (task["expected"] != "YES"):
            raise ValueError("Reference mismatch")
        if task["kind"] == "repair" and (
            len(check["single_fix_failed"]) != 2
            or min(check["single_fix_failed"]) < 1
            or check["public"] != dict(total=3, passed=3, failed=0)
            or check["hidden"] != dict(total=5, passed=5, failed=0)
        ):
            raise ValueError("Non-discriminating fixture")
    return dict(script=found, requests=sum(int(r[-1]) for r in found), references=references)


def freeze(dsh, rehearsal, oracle):
    for name, fn in [
        ("manifest", manifest),
        ("qualification", lambda: qualification(rehearsal, oracle)),
        ("protocol", lambda: protocol(dsh)),
    ]:
        with (HERE / f"{name}.json").open("x") as f:
            print(json.dumps(fn(), ensure_ascii=False, indent=2, sort_keys=True), file=f)


def preflight(dsh):
    frozen_metadata()
    if (
        not __debug__
        or len(set(SCHEDULE)) != 108
        or len(SCHEDULE) != 108
        or MAX_STARTS != 109
        or LIMIT != 10_000_000_000
        or SESSION_RESERVE != 6_291_456_000
        or manifest() != json.loads((HERE / "manifest.json").read_bytes())
        or protocol(dsh) != json.loads((HERE / "protocol.json").read_bytes())
    ):
        raise RuntimeError("The reviewed protocol does not match")
