"""Prove cold recovery with the public, non-billable delivery commitments only."""

import csv
import io
import re
import shutil
import sys
import tempfile
from pathlib import Path

from cryptography.exceptions import InvalidSignature

from cloud.codex.p15 import claim
from cloud.codex.p20.recovery import artifacts, memory, package, run, state
from cloud.codex.p20.recovery.guardian import Vault
from cloud.codex.p20.recovery.image import skeleton
from cloud.codex.p20.recovery.lab import rejects
from cloud.codex.p20.recovery.virtual import Guest, create

from . import dress, judge, meter, transfer
from .core import (
    HERE,
    digest,
    directory,
    disconnected,
    exact,
    file,
    isolated_main,
    load,
    need,
    raw,
    save,
    sha,
)

FILES = ("rollover.sh", "rollover.py", "rollover_guest.py")
LINUX = artifacts.BASE / "linux"
OUTPUT = Path("/out/record.json")


def material(probe=False):
    root = transfer.contract()
    if probe:
        items = list(load(HERE / "practice.json")["pieces"].values())
        reference = "public-smoke"
    else:
        summary = judge.verify()
        content = file(HERE / "deliveries.csv")
        exact(summary["rows"], sha(content))
        items = [
            row["chain"] for row in csv.DictReader(io.StringIO(content.decode()), strict=True)
        ]
        reference = digest(summary)
    exact([len(items), len(set(items))], [6, 6] if probe else [72, 72])
    return dict(
        client=dress.version(),
        base=digest(root),
        data=reference,
        additional=digest({k: sha(file(HERE / k)) for k in FILES}),
        entries=[meter.token(item) for item in items],
        build=root["build"],
    )


def build(folder, n, inputs):
    dest = Path("/tmp/build-cairn")
    dest.mkdir(mode=0o700)
    libs, wheel = package.install(dest)
    published = inputs["build"]
    exact(artifacts.content(wheel), published["wheel"])
    exact(artifacts.files(dest / "venv"), dict(entries=1461, sha256=published["environment"]))
    image = skeleton(LINUX)
    package.product(image, libs)
    package.postgres(image)
    code = Path(memory.__file__).parent
    image.put("init", file(code / "memory.sh"), execute=True)
    image.put("fixture.py", file(code / "guest.py"))
    image.put("test.py", file(HERE / "rollover_guest.py"))
    image.put("positions.json", raw(inputs["entries"]))
    ram = folder / f"ram-{n}"
    image.write(ram)
    dest.rename(Path("/tmp") / f"completed-{n}")
    print("BUILT", n, flush=True)
    return ram


def expect(machine, fields=None):
    message = machine.read(300)
    if message[0] == "FAILED":
        safe = [
            s
            for s in message[1:]
            if re.fullmatch(
                r"(test|fixture|archives|service|archive_verify|safety|store|history)[.]py-\d{1,5}",
                s,
            )
        ]
        print("GUEST_STOP", *safe[-5:], flush=True)
        raise ValueError("Guest check failed")
    if fields:
        exact(message, fields)
    return message


def observe(machine, entries):
    cut = len(entries) // 2

    def segment(verb, first, last):
        for index in range(first, last + 1):
            expect(machine, [verb, str(index)])
            if index == last or index % 6 == 0:
                print(machine.role.upper(), verb, index, flush=True)

    for status in ("SETUP", "DATABASE"):
        expect(machine, [status])
    if machine.role == "origin":
        expect(machine, ["STEP", "READY"])
        segment("ADDED", 1, cut)
        expect(machine, ["STEP", "ARCHIVE"])
        count = cut
    else:
        expect(machine, ["STEP", "RESTORED"])
        expect(machine, ["STEP", "REBOUND"])
        segment("REPLAYED", 1, cut)
        count = len(entries)
        segment("ADDED", cut + 1, count)
        segment("REPLAYED", cut + 1, count)
    kind, trace, catalog, number = expect(machine)
    exact([kind, catalog, number], ["RESULT", digest(entries[:count]), str(count)])
    meter.token(trace)
    if machine.role == "origin":
        expect(machine, ["PARKED"])
        need(machine.process.poll() is None)
        machine.crash()
        need(machine.process.returncode != 0)
        print("SOURCE_STOPPED", flush=True)
    else:
        expect(machine, ["COMPLETE"])
        machine.stop(natural=True)
    return trace


def statement(inputs, boots, image, disk, trace):
    count = len(inputs["entries"])
    exact(len(set(meter.token(v) for v in boots)), 2)
    exact(len(boots), 2)
    return dict(
        domain=state.DOMAIN,
        purpose="observer",
        test="p21-public-receipt-recovery-1",
        version=digest(inputs),
        catalog=digest(inputs["entries"]),
        boots=boots,
        image=meter.token(image),
        disk=meter.token(disk),
        trace=meter.token(trace),
        counts=dict(
            projected=count,
            restored=count // 2,
            excluded=1,
            replayed=count,
            id_conflicts=2,
            invalid_transfers=5,
        ),
        power_loss_after_export=True,
        physically_separate=False,
        authorized=False,
        requests=0,
    )


def verify(record, inputs):
    exact(sorted(record), ["public", "receipt"])
    payload = record["receipt"]["payload"]
    proof = statement(inputs, *(payload[k] for k in ("boots", "image", "disk", "trace")))
    claim.verify(record["receipt"], meter.token(record["public"]), proof)
    return digest(record)


def exercise(folder, inputs):
    vault = Vault(folder / "temporary")
    version = digest(inputs)
    first, second = (build(folder, n, inputs) for n in (1, 2))
    image = artifacts.content(first)
    exact(artifacts.content(second), image)
    need(not first.samefile(second))
    disk = create(folder / "export", 64)
    source = Guest(LINUX, first, disk, "origin")
    try:
        trace = observe(source, inputs["entries"])
    finally:
        source.crash()
    # Only the externally durable disk and the supervisor survive power loss.
    move = memory.Transfer(vault, source.boot, trace, version, first, disk)
    copy = folder / "incoming"
    shutil.copyfile(disk, copy)
    with copy.open("r+b") as stream:
        value = stream.read(1)
        stream.seek(0)
        stream.write(bytes([value[0] ^ 1]))
    with rejects("", InvalidSignature):
        move.verify(version, first, copy)
    shutil.copyfile(disk, copy)
    with rejects("", InvalidSignature):
        move.verify("0" * 64, first, copy)
    with rejects("Not a fresh receiver"):
        move.consent(vault, source.boot)
    move.verify(version, second, copy)
    target = Guest(LINUX, second, copy, "destination")
    try:
        with rejects("", InvalidSignature):
            move.apply(move.consent(vault, "different"), target.boot, version, second, copy)
        accepted = move.consent(vault, target.boot)
        move.apply(accepted, target.boot, version, second, copy)
        with rejects("Already released"):
            move.apply(accepted, target.boot, version, second, copy)
        target.send("APPLY", target.boot)
        exact(observe(target, inputs["entries"]), trace)
    finally:
        target.crash()
    move.verify(version, first, disk)
    move.verify(version, second, copy)
    boots = [digest([vault.signer, m.boot]) for m in (source, target)]
    proof = statement(inputs, boots, image, artifacts.content(copy), trace)
    exact(proof.pop("domain"), state.DOMAIN)
    record = dict(public=vault.signer, receipt=vault.issue(proof.pop("purpose"), **proof))
    verify(record, inputs)
    return record


def main():
    disconnected()
    mode, work = sys.argv[1:]
    folder = Path(work)
    program = run.preflight(folder)
    directory(OUTPUT.parent)
    need(mode in ("smoke", "transfer", "audit"))
    probe = mode == "smoke"
    inputs = material(probe)
    if mode == "audit":
        exact(sorted(p.name for p in OUTPUT.parent.iterdir()), [OUTPUT.name])
        record = load(OUTPUT, private=True)
        exact(record, load(HERE / "rollover.json"))
    else:
        need(probe or not list(OUTPUT.parent.iterdir()), "PRESERVE")
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            record = exercise(Path(tmp), inputs)
    exact(inputs, material(probe))
    exact(program, run.identity())
    need(not list(folder.iterdir()))
    artifacts.validate()
    proof = verify(record, inputs)
    if mode == "transfer":
        save(OUTPUT, record)
        exact(verify(load(OUTPUT, private=True), inputs), proof)
    print("VERIFIED", mode, proof, flush=True)
    print("CLEAN", flush=True)


if __name__ == "__main__":
    isolated_main(main)
