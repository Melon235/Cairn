"""Networkless controller for the independent post-seal oracle and audit receipts."""

import fcntl
import json
import os
import re
import socket
import sys
import tempfile
from pathlib import Path

from cloud.codex.p20.selection import digest, require

from . import oracle
from .acquire import BASE, HERE, checksum, private
from .packet import encode, save
from .results import export, recover, report, score, sealed

OUTPUT = BASE / "assessment"
SIDES = ("old", "fixed")


def identity():
    materials = [*sorted(HERE.glob("*.py")), HERE.parent / "judge.sh", oracle.PRIOR]
    return digest(encode({str(p.relative_to(HERE.parents[1])): checksum(p) for p in materials}))


def validate_side(side, count):
    require(isinstance(side, dict), "Expected result")
    if side["phase"] != "RAN":
        require(set(side) == {"phase"} and side["phase"] in oracle.PHASES, "Unknown failure")
        return
    for k in ("tests", "wheel"):
        require(re.fullmatch(r"[a-f0-9]{64}", side[k]), "Invalid fingerprint")
    oracle.validate(
        {k: v for k, v in side.items() if k not in {"tests", "wheel", "phase"}}, count
    )


def verify(pair, case):
    require(set(pair) == set(SIDES), "Missing side")
    n = len(case["failed"])
    control = len(case["controls"])
    require(n and control, "Empty labels")
    for side in pair.values():
        validate_side(side, n + control)
    if any(side["phase"] != "RAN" for side in pair.values()):
        return "INFRA"
    old, new = pair["old"], pair["fixed"]
    require(
        old["tests"] == new["tests"] and old["wheel"] != new["wheel"],
        "Unpaired installation or tests",
    )
    if any(
        r["extra"] or not set(r["events"]) <= {"PASS", "FAIL", "ERROR"} for r in pair.values()
    ):
        return "INCOMPLETE"
    if any(set(r["events"][n:]) != {"PASS"} for r in pair.values()):
        return "CONTROL"
    if set(new["events"]) != {"PASS"} or new["exit"] != 0:
        return "FIX_FAILED"
    if not set(old["events"][:n]) <= {"FAIL", "ERROR"} or old["exit"] != 1:
        return "NO_REPRODUCTION"
    return "VERIFIED"


def summary(observation, pair):
    case = observation.case
    n = len(case["failed"])
    result = dict(
        n=observation.ordinal,
        defects=n,
        controls=len(case["controls"]),
        outcome=verify(pair, case),
    )
    # A freshly built pair is in evaluation order, an encoded pair in lexical
    # order. Both paths must produce exactly the same column order.
    for key in SIDES:
        r = pair[key]
        result[key + "_phase"] = r["phase"]
        if r["phase"] == "RAN":
            events = r["events"]
            for name in ("PASS", "FAIL", "ERROR"):
                result[key + "_" + name.lower()] = events[:n].count(name)
            result[key + "_control_pass"] = events[n:].count("PASS")
            result[key + "_extra"] = r["extra"]
    return result


def prepare(terminal, mode):
    runs = sorted(OUTPUT.iterdir())
    expected = [f"run-{i:03}" for i in range(1, len(runs) + 1)]
    require([p.name for p in runs] == expected and len(runs) < 999, "Assessment inventory")
    header = encode({"terminal": terminal, "tools": identity()})
    if runs and sealed(private(runs[-1]) / "header") == header:
        return runs[-1]
    require(mode == "grade", "No matching judgment")
    folder = private(OUTPUT / f"run-{len(runs) + 1:03}")
    save(folder / "header", header)
    return folder


def grade(items, mode):
    folder = prepare(items[-1].seal, mode)
    previous = checksum(folder / "header")
    rows = []
    print("ASSESSMENT", folder.name, previous, flush=True)
    paths = {p.name for p in folder.iterdir()}
    require(
        paths <= {"header", "complete", *(f"{i:02}.json" for i in range(1, 25))}, "Junk output"
    )
    for item in items:
        i = item.ordinal
        path = folder / f"{i:02}.json"
        meta = dict(n=i, observation=item.seal, previous=previous)
        if path.exists():
            raw = sealed(path)
            pair = json.loads(raw)["pair"]
            require(raw == encode(dict(meta, pair=pair)), "Stale assessment")
        else:
            require(
                mode == "grade"
                and "complete" not in paths
                and not any(f"{n:02}.json" in paths for n in range(i + 1, 25)),
                "Incomplete judgment",
            )
            pair = {}
            for key in SIDES:
                with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
                    pair[key] = oracle.exercise(Path(tmp), item.case, key == "fixed")
            verify(pair, item.case)
            raw = encode(dict(meta, pair=pair))
            save(path, raw)
        previous = digest(raw)
        row = summary(item, pair)
        rows.append(row)
        print(
            "PAIR",
            i,
            row["outcome"],
            *[pair[s].get("events", pair[s]["phase"]) for s in SIDES],
            flush=True,
        )
        if row["outcome"] in {"INFRA", "INCOMPLETE"}:
            raise RuntimeError("Incomplete checks, keep this attempt for review")
    end = folder / "complete"
    if mode == "grade" and not end.exists():
        save(end, previous.encode())
    require(sealed(end) == previous.encode(), "Judgment terminal mismatch")
    print("JUDGMENT", previous, flush=True)
    return rows


def main(mode):
    require(
        __debug__
        and mode in {"controls", "grade", "score", "audit"}
        and {name for _, name in socket.if_nameindex()} == {"lo"}
        and not Path("/run/docker.sock").exists()
        and not {"DEEPSEEK_API_KEY", "OPENAI_API_KEY", "GITHUB_ACTIONS", "CAIRN_DSN"}
        & os.environ.keys(),
        "Isolated controller required",
    )
    if mode == "controls":
        from .controls import smoke

        smoke()
        return
    items = recover()
    rows = [score(o) for o in items]
    report(rows)
    predictions = export(rows)
    print("PREDICTIONS", items[-1].seal, "CSV", digest(predictions), flush=True)
    if mode == "score":
        return
    folder = os.open(OUTPUT, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        verdicts = grade(items, mode)
    finally:
        os.close(folder)
    checks = export(verdicts)
    print("CHECKS", len(verdicts), digest(checks), flush=True)
    for name, body in [("rank.csv", predictions), ("checks.csv", checks)]:
        if mode == "audit":
            require((HERE / name).read_bytes() == body, "Published report drift")
        else:
            print("BEGIN", name)
            print(body.decode(), end="")
            print("END", name)
    if mode == "audit":
        print("PUBLISHED_BYTES_MATCH", flush=True)
    require(
        all(r["outcome"] == "VERIFIED" for r in verdicts),
        "One or more negative controls failed",
    )
    print("CLEAN")


if __name__ == "__main__":
    os.umask(0o077)
    main(sys.argv[1])
