"""Power loss, disk custody and reconstruction of a closed prefix on another kernel."""

import os
import re
import shutil
import sys
import tempfile
import zlib
from pathlib import Path

from cryptography.exceptions import InvalidSignature

from cloud.codex.p20.recovery import artifacts, memory, package, run
from cloud.codex.p20.recovery.guardian import Vault
from cloud.codex.p20.recovery.image import skeleton
from cloud.codex.p20.recovery.lab import rejects
from cloud.codex.p20.recovery.virtual import Guest, create
from cloud.codex.p21 import rollover
from cloud.codex.p21.core import (
    HASH,
    digest,
    directory,
    disconnected,
    exact,
    file,
    load,
    need,
    raw,
    save,
    sha,
)
from cloud.codex.p22 import install

from . import common, demo, plan, pressure, volume

FILES = ("machines.sh", "fleet.py", "machine_guest.py", "volume.py", "pressure.py")
BASE = artifacts.BASE / "linux"
CHECKS = ("changed_disk", "build_drift", "same_kernel", "wrong_target", "second_apply")


def code():
    return digest([common.fingerprint(FILES), common.inputs(), run.identity(), demo.IMAGE])


def synthetic(probe):
    schedule = plan.schedule("study")[: 2 if probe else 48]
    seeds = {}
    trees = {}
    rows = []
    for cell in schedule:
        p, arm, i = cell["project"], cell["arm"], cell["number"]
        start = {
            "app/tool.py": "def report(): return 0\n",
            "app/__init__.py": "",
            "check/run.py": "# No external service\n",
        }
        seeds[str(p)] = start
        current = trees.setdefault((p, arm), start.copy())
        brief = dict(
            meta={
                "app/pyproject.toml": f'[project]\nname="test{p}"\n',
                "check/ticket.json": raw({"version": cell["step"]}).decode(),
            }
        )
        current.update(brief["meta"])
        before = volume.snapshot(current)
        delta = {
            "app/tool.py": f"def report(): return {i}\n",
            "check/example.json": raw({"outcome": i}).decode(),
        }
        current.update(delta)
        rows.append(
            dict(
                cell=cell,
                start=before,
                end=volume.snapshot(current),
                brief=brief,
                base=digest(["base", cell])[:40],
                commit=digest(["new", cell])[:40],
                delta=delta,
                passed=bool(i % 2),
                closed=digest(["exercise", i]),
                grade=digest(["case", i]),
            )
        )
    return common.attested(
        volume.PURPOSE,
        dict(
            seeds=seeds,
            records=rows,
            status="probe" if probe else "exercise",
            root=digest(rows),
        ),
    )


def prepare(note):
    anchor = digest(note)
    reference = volume.verify(note, anchor)
    for i, row in enumerate(note["payload"]["records"]):
        exact(row["cell"], plan.schedule("study")[i])
    blob = zlib.compress(raw(note), 9)
    exact(volume.expand(blob), note)
    return dict(reference=reference, anchor=anchor, transport=sha(blob)), blob


def build(folder, label, manifest):
    wheel, installed = install.build()
    exact(installed, demo.IMAGE, "INSTALL")
    install.receipt(wheel)
    image = skeleton(BASE)
    package.product(image, install.LIB)
    package.postgres(image)
    shared = Path(memory.__file__).parent
    image.put("init", file(shared / "memory.sh"), execute=True)
    for source, dest in [
        (shared / "guest.py", "fixture.py"),
        (Path(rollover.__file__).parent / "rollover_guest.py", "restore.py"),
        (common.HERE / "volume.py", "volume.py"),
        (common.HERE / "machine_guest.py", "test.py"),
    ]:
        image.put(dest, file(source))
    image.put("manifest", raw(manifest))
    path = folder / label
    image.write(path)
    # Preserve separate installs until both kernels complete.
    install.WORK.rename(install.WORK.with_name("installed-" + label))
    print("REBUILT", label, installed["entries"], flush=True)
    return path


def expect(machine, wanted=None):
    reply = machine.read(600)
    if reply[0] in ("STOP", "FAILED"):
        labels = [
            s for s in reply[1:] if re.fullmatch(r"[A-Za-z_]{2,30}|[a-z_]{1,20}\.py-\d{1,5}", s)
        ]
        print("GUEST_STOP", *labels[:7], flush=True)
        need(False, "GUEST")
    if wanted is not None:
        if reply != wanted:
            print("MISMATCH", wanted[0], reply[0][:14], flush=True)
        exact(reply, wanted, "ORDER")
    return reply


def observe(machine, manifest):
    ref = manifest["reference"]
    entries = ref["entries"]
    n = len(entries)

    def segment(verb):
        for i in range(1, n + 1):
            expect(machine, [verb, str(i)])
            if i % 8 == 0 or i == n:
                print(machine.role.upper(), verb, i, flush=True)

    def trees():
        expect(machine, ["TREES", str(len(ref["trees"])), str(n), digest(ref)])

    expect(machine, ["SETUP"])
    expect(machine, ["DATABASE"])
    source = machine.role == "origin"
    if source:
        expect(machine, ["STEP", "READY"])
        segment("ADDED")
        expect(machine, ["STEP", "ARCHIVE"])
        trees()
    else:
        trees()
        expect(machine, ["STEP", "RESTORED"])
        expect(machine, ["STEP", "REBOUND"])
        segment("REPLAYED")
        expect(machine, ["ADDED", str(n + 1)])
        expect(machine, ["REPLAYED", str(n + 1)])
        entries = [*entries, digest(["receiver-test", manifest])]
    kind, trace, root, count = expect(machine)
    exact([kind, root, count], ["RESULT", digest(entries), str(len(entries))])
    need(HASH.fullmatch(trace))
    if source:
        expect(machine, ["PARKED"])
        need(machine.process.poll() is None)
        machine.crash()
        need(machine.process.returncode != 0)
        print("SOURCE_STOPPED", n, flush=True)
        return trace, None
    kind, size, checksum = expect(machine)
    need(kind == "RETURN" and size.isdigit() and 0 < int(size) < volume.MAX)
    result = bytearray()
    for i in range(0, int(size), 768):
        kind, index, part = expect(machine)
        exact([kind, index], ["PART", str(i)])
        result.extend(bytes.fromhex(part))
    exact([len(result), sha(result)], [int(size), checksum])
    expect(machine, ["RESTORED_BYTES", size])
    expect(machine, ["COMPLETE"])
    machine.stop(natural=True)
    return trace, volume.expand(bytes(result))


def transfer(folder, manifest, blob, images, build_id):
    vault = Vault(folder / "custody")
    disk = create(folder / "source", 64)
    with disk.open("r+b") as stream:
        stream.seek(volume.OFFSET)
        stream.write(len(blob).to_bytes(8, "big") + blob)
        stream.flush()
        os.fsync(stream.fileno())
    first, second = images
    origin = Guest(BASE, first, disk, "origin")
    print("BOOTED_ORIGIN", flush=True)
    try:
        trace, _ = observe(origin, manifest)
    finally:
        origin.crash()
    move = memory.Transfer(vault, origin.boot, trace, build_id, first, disk)
    copy = folder / "receiver"
    shutil.copyfile(disk, copy)
    with copy.open("r+b") as stream:
        first_byte = stream.read(1)
        stream.seek(0)
        stream.write(bytes([first_byte[0] ^ 1]))
    with rejects("", InvalidSignature):
        move.verify(build_id, second, copy)
    shutil.copyfile(disk, copy)
    need(not disk.samefile(copy))
    with rejects("", InvalidSignature):
        move.verify("0" * 64, second, copy)
    with rejects("Not a fresh receiver"):
        move.consent(vault, origin.boot)
    move.verify(build_id, second, copy)
    target = Guest(BASE, second, copy, "destination")
    try:
        with rejects("", InvalidSignature):
            move.apply(move.consent(vault, "wrong"), target.boot, build_id, second, copy)
        permit = move.consent(vault, target.boot)
        move.apply(permit, target.boot, build_id, second, copy)
        with rejects("Already released"):
            move.apply(permit, target.boot, build_id, second, copy)
        target.send("APPLY", target.boot)
        print("BOOTED_RECEIVER", flush=True)
        final, parcel = observe(target, manifest)
        exact(final, trace, "RESTORE")
    finally:
        target.crash()
    move.verify(build_id, first, disk)
    move.verify(build_id, second, copy)
    boots = [digest([vault.signer, m.boot]) for m in (origin, target)]
    need(len(set(boots)) == 2)
    return parcel, dict(
        boots=boots,
        disk=artifacts.content(copy),
        trace=trace,
        release=digest(permit),
        snapshot=digest(move.record),
        refused=list(CHECKS),
    )


def validate(note):
    data = common.attest("recovery", note)
    exact(data["code"], code(), "PROGRAM")
    role = data["mode"]
    need(role in ("probe", "rebuild", "cold", "recapture"))
    exact(data["client"], demo.IMAGE)
    exact(data["physical"], False)
    exact(data["provider"], 0)
    exact(data["builds"], [3, 3] if role == "rebuild" else [1, 1])
    exact(data["count"], 2 if role == "probe" else 48)
    exact(data["trees"], 2 if role == "probe" else 16)
    need(
        all(
            HASH.fullmatch(data[k])
            for k in ("image", "anchor", "manifest", "restored", "parcel")
        )
    )
    metrics = data["recovery"]
    exact(metrics["refused"], list(CHECKS))
    need(len(set(metrics["boots"])) == len(metrics["boots"]) == 2)
    need(all(HASH.fullmatch(s) for s in metrics["boots"]))
    need(all(HASH.fullmatch(metrics[k]) for k in ("disk", "trace", "release", "snapshot")))
    return data


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("probe", "rebuild", "cold", "recapture"))
    folder = pressure.workspace()
    program = run.preflight(folder)
    key = code()
    base = common.OUT
    directory(base)
    need(not list(base.iterdir()), "SPENT")
    if mode in ("probe", "rebuild"):
        document = synthetic(mode == "probe")
    else:
        ready = load(Path("/tested/recovery.json"), private=True)
        exact(validate(ready)["mode"], "rebuild")
        exact(ready, load(common.HERE / "rebuild.json"))
        document = load(Path("/frozen/handoff"), private=True)
        exact(document["payload"]["status"], "study")
    manifest, blob = prepare(document)
    save(base / "intent", dict(mode=mode, code=key, manifest=digest(manifest)))
    copies = 3 if mode == "rebuild" else 1
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        t = Path(tmp)
        images = []
        for side in ("source", "receiver"):
            for i in range(1, copies + 1):
                images.append(build(t, f"{side}-{i}", manifest))
        need(len({a.stat().st_ino for a in images}) == len(images))
        hashes = {artifacts.content(p) for p in images}
        exact(len(hashes), 1)
        image = hashes.pop()
        parcel, metrics = transfer(t, manifest, blob, [images[copies - 1], images[-1]], key)
        need(all(artifacts.content(p) == image for p in images))
        reopened = volume.reopen(parcel, document["payload"]["seeds"])
        exact(volume.verify(reopened, manifest["anchor"]), manifest["reference"])
        exact(reopened, document, "TRANSPORT")
    exact(program, run.identity())
    exact(code(), key)
    need(not list(folder.iterdir()))
    artifacts.validate()
    ref = manifest["reference"]
    view = dict(
        mode=mode,
        code=key,
        manifest=digest(manifest),
        client=demo.IMAGE,
        builds=[copies, copies],
        image=image,
        anchor=manifest["anchor"],
        restored=digest(ref),
        trees=len(ref["trees"]),
        parcel=digest(parcel),
        count=ref["count"],
        recovery=metrics,
        physical=False,
        provider=0,
    )
    note = common.attested("recovery", view)
    exact(validate(note), view)
    save(base / "parcel", parcel)
    save(base / "recovery.json", note)
    print("COLD_RESTORE", mode, ref["count"], len(ref["trees"]), digest(note), flush=True)


if __name__ == "__main__":
    common.run(main)
