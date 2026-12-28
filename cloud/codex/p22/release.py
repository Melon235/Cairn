"""Offline grader. Rebuild from the sealed deliveries only after the entire C run."""

import sys
import tempfile
from contextlib import nullcontext
from pathlib import Path

from cairn_continuity.use import Grade, Trace, assess
from cloud.codex.p21.core import (
    HASH,
    digest,
    directory,
    disconnected,
    exact,
    file,
    load,
    need,
    save,
    sha,
)

from . import acceptance as gate
from . import design, factors, lab

RESULT = "release.json"
INCOMING = Path("/audit")
ARCHIVE = Path("/graded")


def version():
    return digest(
        [
            factors.version(),
            {
                name: sha(file(lab.HERE / name))
                for name in ("acceptance.py", "release.py", "release.sh")
            },
            {
                name: sha(file(lab.HERE.parent / "p21" / name))
                for name in ("boxes.py", "guest.py", "libraries.py", "packet.py")
            },
        ]
    )


def verify(n, content, observed):
    _, body, _ = gate.deployed(n, content)
    exact(observed["application"], sha(body))
    exact(observed["delivery"], digest(content))
    need(HASH.fullmatch(observed["wheel"]))
    return gate.verdict(observed)


def controls(variants):
    exact(sorted(variants), sorted(gate.CONTROLS))
    need(variants["reference"]["accepted"] == 1 and variants["previous"]["accepted"] == 0)
    for name in gate.FAULTS:
        need(
            variants[name]["accepted"] == 0 and variants[name]["behavior"] == 0,
            "SURVIVING_FAULT",
        )
    need(variants["previous"]["behavior"] == 0 and variants["previous"]["examples"] == 0)
    weak = [k for k in gate.FAULTS if variants[k]["local"]]
    need(weak and len(weak) < len(gate.FAULTS))
    return dict(
        controls=len(variants),
        faults_detected=len(gate.FAULTS),
        local_misses=weak,
        example_misses=[k for k in gate.FAULTS if variants[k]["examples"]],
    )


def summarize(before, rows, variants):
    exact([(r["block"], r["arm"]) for r in rows], design.schedule())
    for old, new in zip(before, rows, strict=True):
        for key in ("block", "arm", "material"):
            exact(old[key], new[key])
        exact(old["local_after"], new["local"])
        exact(new["accepted"], int(all(new[k] for k in ("local", "behavior", "examples"))))
        need(set(new["failed"]) <= set(gate.COUNTS))
        need(
            all(
                type(count) is int and 0 < count <= gate.COUNTS[key]
                for key, count in new["failed"].items()
            )
        )
        exact(new["behavior"], int(not new["failed"]))
    return dict(
        controls=controls(variants),
        differences={
            key: design.rollup(rows, key)
            for key in ("local", "examples", "behavior", "accepted")
        },
        checks=sum(gate.COUNTS.values()) * (len(rows) + len(variants)),
        local_only=sum(r["local"] and not r["accepted"] for r in rows),
        example_only=sum(r["examples"] and not r["behavior"] for r in rows),
    )


def smoke():
    n = gate.SAMPLE
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        prior = gate.build_legacy(Path(tmp))
        for code in ("reference", "previous", "recovery", "edge"):
            content = gate.mutant(n, code)
            outcome = verify(n, content, gate.execute(n, content, prior))
            exact(outcome["accepted"], int(code == "reference"), "EXPECTED_CONTROL")
            print("SMOKE", code, outcome["accepted"], len(outcome["failed"]), flush=True)


def decode_incoming():
    rows, records, evidence = factors.load_chain(INCOMING)
    expected = dict(rows=rows, results=factors.summary(rows), evidence=evidence)
    exact(load(INCOMING / factors.RESULT, private=True), expected)
    exact(load(lab.HERE / factors.RESULT), expected)
    return rows, records, digest(expected)


def bind(record, content, outcome):
    trace = Trace.model_validate(record["trace"])
    proof = Grade(
        trace=record["seal"], artifact=digest(content), passed=bool(outcome["accepted"])
    )
    seen = assess(trace, record["seal"], digest(content), grade=proof)
    exact(seen.model_dump(), dict(record["result"], accepted=bool(outcome["accepted"])))


def process(mode):
    capture = mode == "grade"
    rerun = mode == "rebuild"
    directory(ARCHIVE)
    before, records, proof = decode_incoming()
    code = version()
    link = digest([proof, code])
    variants = {}
    rows = []
    units = [(name, gate.SAMPLE, gate.mutant(gate.SAMPLE, name)) for name in gate.CONTROLS]
    for prev, record in zip(before, records, strict=True):
        units.append((None, prev["block"], record["responses"][-1]["content"]))
    names = [f"{i:02d}.json" for i in range(1, len(units) + 1)] + [RESULT]
    listed = sorted(p.name for p in ARCHIVE.iterdir())
    exact(listed, names[: len(listed)])
    work = tempfile.TemporaryDirectory(dir="/tmp") if capture or rerun else nullcontext()
    with work as tmp:
        previous = gate.build_legacy(Path(tmp)) if tmp else None
        for idx, (variant, n, content) in enumerate(units, 1):
            path = ARCHIVE / names[idx - 1]
            meta = dict(
                previous=link, number=idx, block=n, variant=variant, delivery=digest(content)
            )
            if capture and not path.exists():
                fresh = gate.execute(n, content, previous)
                exact(version(), code)
                save(path, dict(meta, data=fresh))
            packed = load(path, private=True)
            exact(packed, dict(meta, data=packed["data"]))
            link = digest(packed)
            if rerun:
                exact(gate.execute(n, content, previous), packed["data"], "REBUILD_DIFFERENCE")
            result = verify(n, content, packed["data"])
            if variant:
                variants[variant] = result
            else:
                old = before[len(rows)]
                bind(records[len(rows)], content, result)
                rows.append(dict(block=n, arm=old["arm"], material=old["material"], **result))
            if capture or rerun:
                print("INSTALLED", idx, link[:12], flush=True)
    output = dict(
        code=code,
        chain=link,
        incoming=proof,
        controls=variants,
        rows=rows,
        results=summarize(before, rows, variants),
    )
    if capture and not (ARCHIVE / RESULT).exists():
        save(ARCHIVE / RESULT, output)
    exact(load(ARCHIVE / RESULT, private=True), output)
    if not capture:
        exact(load(lab.HERE / RESULT), output)
    print("RELEASE", len(units), digest(output), flush=True)


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("smoke", "grade", "audit", "rebuild"))
    if mode == "smoke":
        smoke()
    else:
        process(mode)


if __name__ == "__main__":
    lab.isolated(main)
