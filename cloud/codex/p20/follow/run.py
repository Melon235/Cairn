"""Seal a separate correction study. Never rewrite the first blind observations."""

import fcntl
import json
import os
import re
import sys
import tempfile
from pathlib import Path

from cloud.codex.p15b.common import ROOT
from cloud.codex.p20 import confirm
from cloud.codex.p20.blind import packet, run
from cloud.codex.p20.blind.packet import encode, save
from cloud.codex.p20.blind.results import sealed
from cloud.codex.p20.selection import digest, require

from . import materials

METHODS = ("guided", "handoff", "report")
ROUTES = {"DIRECT", "MATCH", "ABSENT", "AMBIGUOUS", "SYMBOL"}
MODES = {"contrast", "narratives"}
FOLDER = Path("/results")


def identity():
    sources = [
        ROOT / "pyproject.toml",
        ROOT / "uv.lock",
        ROOT / "README.md",
    ]
    sources.extend((ROOT / "cloud/codex/p20").glob("*.py"))
    sources.append(ROOT / "cloud/codex/p20/check.sh")
    for d in (
        "src/cairn",
        "integrations/dsh",
        "cloud/codex/p20/follow",
        "cloud/codex/p20/blind",
        "cloud/codex/p15",
        "cloud/codex/p15b",
        "cloud/codex/p17",
        "cloud/codex/p18",
        "evaluation/development/flash",
        "tests/integration",
    ):
        sources.extend(
            p
            for p in (ROOT / d).rglob("*")
            if p.suffix in {".py", ".sql", ".mjs", ".sh", ".json", ".toml"}
            and p.is_file()
            and "node_modules" not in p.parts
        )
    require(all(p.resolve() == p for p in sources), "Aliased code")
    files = {p.relative_to(ROOT).as_posix(): digest(p.read_bytes()) for p in sources}
    return digest(encode(files))


def verify(data, record, tree):
    require(
        data["input"] == digest(encode(record))
        and data["status"] in run.STATES | {"REPORT"}
        and set(data) <= {"input", "status", "arrivals", "before", "route", *METHODS}
        and type(data["arrivals"]) is int
        and 0 <= data["arrivals"] <= 2,
        "Wrong observation",
    )
    allowed = {digest(name.encode()) for name in tree}
    for method in METHODS:
        if method not in data:
            require(data["status"] != "OK", "Missing projection")
            continue
        r = data[method]
        require(
            set(r) == {"size", "candidates", "view"}
            and re.fullmatch("[a-f0-9]{64}", r["view"])
            and type(r["size"]) is int
            and 0 < r["size"] <= 3672,
            "Invalid payload",
        )
        items = r["candidates"]
        require(
            len(items) == len({k for k, n in items}) <= 8
            and all(k in allowed and type(n) is int and n > 0 for k, n in items)
            and sum(n for _, n in items) < r["size"],
            "Unexpected source",
        )
    if "before" in data:
        require(data["before"] in ROUTES, "Unregistered legacy path")
    if "route" in data:
        require(data["route"] in ROUTES | {"REPORT"}, "Unregistered decision")
    if data["status"] == "OK":
        require(
            {"route", "before"} <= data.keys()
            and data["arrivals"] == 1 + bool(data["report"]["candidates"]),
            "Missing live client",
        )


def check(mode, path):
    require(mode in MODES, "Unknown run")
    return (packet if mode == "contrast" else materials).check(path)


def start(mode, code):
    return encode(
        dict(
            study=mode,
            code=code,
            selection=confirm.PLAN if mode == "narratives" else "Django-development",
        )
    )


def link(path, meta, record, tree):
    raw = sealed(path)
    data = json.loads(raw)["data"]
    require(raw == encode(dict(meta, data=data)), "Stale observation")
    verify(data, record, tree)
    return data, digest(raw)


def collect(mode):
    folder = Path("/blind")
    inputs = [f"{i:02}" for i in range(1, 25)]
    require(sorted(p.name for p in folder.iterdir()) == inputs, "Missing cases")
    paths = {p.name for p in FOLDER.iterdir()}
    require(
        paths <= {"start", "complete", *(key + ".json" for key in inputs)}, "Extra observations"
    )
    code = identity()
    pin = FOLDER / "start"
    if not paths:
        save(pin, start(mode, code))
    require(sealed(pin) == start(mode, code), "Reader drift")
    previous = digest(sealed(pin))
    print("SOURCE", code, flush=True)
    for n, key in enumerate(inputs, 1):
        record, tree = check(mode, folder / key)
        require(record["ordinal"] == n, "Case changed")
        dest = FOLDER / (key + ".json")
        meta = dict(previous=previous, ordinal=n)
        if not dest.exists():
            require(
                "complete" not in paths
                and not any(other + ".json" in paths for other in inputs[n:]),
                "Gap in chain",
            )
            data = run.observe(folder / key, group="follow")
            if data is None:
                data = {"input": digest(encode(record)), "status": "WORKER", "arrivals": 0}
            verify(data, record, tree)
            require(identity() == code, "Reader changed during collection")
            save(dest, encode(dict(meta, data=data)))
        data, previous = link(dest, meta, record, tree)
        print("OBSERVED", n, data["status"], flush=True)
    end = FOLDER / "complete"
    if not end.exists():
        save(end, previous.encode())
    require(sealed(end) == previous.encode(), "End marker drift")
    print("COMPLETE", mode, previous, flush=True)


def smoke():
    tree = {
        "src/ship/totals.py": b"def invoice_totals(): pass\n",
        "src/ship/labels.py": b"def category(): pass\n",
    }
    question = "Invoice totals omit a row after the table is filtered.\nThe example sets debug_flag=True."
    for prompt, expected in [(question, "REPORT"), ("find debug_flag\n" + question, "ABSENT")]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            record = dict(
                ordinal=1, project="pytest-dev/pytest", task=prompt, tree=packet.inventory(tree)
            )
            for name, body in tree.items():
                dst = root / "code" / name
                dst.parent.mkdir(parents=True, exist_ok=True)
                save(dst, body)
            save(root / "request.json", encode(record))
            require(materials.check(root) == (record, tree), "Invalid control")
            data = run.observe(root, group="follow")
            require(data is not None, "Worker stopped")
            verify(data, record, tree)
            print(
                "SMOKE",
                data["status"],
                data.get("before"),
                data.get("route"),
                data["arrivals"],
                flush=True,
            )
            require(
                data["status"] == "OK"
                and data["before"] == "ABSENT"
                and data["route"] == expected,
                "Smoke failed",
            )


if __name__ == "__main__":
    os.umask(0o077)
    require(
        __debug__
        and len(sys.argv) == 2
        and sys.argv[1] in MODES | {"narrative-smoke"}
        and not {"CAIRN_DSN", "GITHUB_ACTIONS", "DEEPSEEK_API_KEY", "OPENAI_API_KEY"}
        & os.environ.keys(),
        "Unexpected supervisor",
    )
    if sys.argv[1] == "narrative-smoke":
        smoke()
        print("CLEAN")
        sys.exit(0)
    directory = os.open(FOLDER, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        collect(sys.argv[1])
    finally:
        os.close(directory)
    print("CLEAN")
