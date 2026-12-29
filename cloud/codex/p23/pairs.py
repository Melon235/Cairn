"""Complete the unobserved cells after the legacy explicit-path comparison refused."""

import sys
from pathlib import Path

from cloud.codex.p15b.common import send
from cloud.codex.p21 import installer
from cloud.codex.p21.core import (
    ZERO,
    digest,
    directory,
    disconnected,
    exact,
    file,
    load,
    need,
    save,
    sha,
    sync,
)

from . import common, demo, lab, mechanism, probes, scoring

ORIGINAL = "4a2b8b97b193f46c59db6fc6c7705d470e952919ae87a15b35a52d7dc09fc64e"
FRAGMENT = "fdb0d64ced07ff2c8ac81056fc004bde750a77bb92ccdf1bc3db6403de70b0ae"
HAVE = probes.HISTORY[:5]
OLD = Path("/fragment")


def version():
    code = common.fingerprint(
        [
            "pair_worker.py",
            "pairs.py",
            "pairs.sh",
            "gateway.py",
            "recall.py",
            "lab.py",
            "mechanism.py",
            "probes.py",
            "scoring.py",
        ]
    )
    return digest([ORIGINAL, FRAGMENT, common.inputs(), demo.IMAGE, code])


def retained(job):
    directory(OLD)
    exact(digest({p.name: sha(file(p, private=True)) for p in OLD.iterdir()}), FRAGMENT)
    original = dict(
        version=ORIGINAL,
        kind="adjacent",
        n=1,
        variant="prior",
        index=1,
        job=digest(job),
        previous=ZERO,
        client=demo.IMAGE,
    )
    exact(load(OLD / "intent", private=True), original)
    note = load(OLD / "transition", private=True)
    before = common.attest("transition", note)
    exact(before["intent"], digest(original))
    mechanism.history_receipt(job, before["receipt"])
    mechanism.validate(before["start"], job["files"], job["prior"], first=True)
    current = job["files"] | job["change"]
    result = {"start": before["start"], "original": digest(note)}
    for i, name in enumerate(HAVE):
        result[name] = load(OLD / name, private=True)
        mechanism.validate(result[name], current, job["texts"][i])
    return result


def remaining(resume):
    return probes.HISTORY[len(HAVE) :] if resume else probes.HISTORY


def process(child, folder, job, mode, intent, resume):
    send(dict(job, resume=resume), child.stdin)
    if mode == "prior":
        former = installer.line(child, 300)
        if resume:
            exact(former["start"], None)
        else:
            mechanism.validate(former["start"], job["files"], job["prior"], first=True)
        approval = mechanism.history_receipt(job, former["receipt"])
        transition = common.attested("transition", dict(intent=digest(intent), **former))
        save(folder / "transition", transition)
        exact(
            common.attest("transition", load(folder / "transition", private=True)),
            transition["payload"],
        )
        send(approval, child.stdin)
    for test in remaining(resume):
        save(folder / test, installer.line(child, 300))
        send("NEXT", child.stdin)
    if mode == "prior":
        save(folder / "reject", installer.line(child, 300))
        send("NEXT", child.stdin)
    exact(installer.line(child), "SEALED")


def inspect(folder, job, mode, intent, resume):
    directory(folder)
    exact(load(folder / "intent", private=True), intent)
    names = {"intent", *remaining(resume)}
    current = job["files"] | job.get("change", {})
    result = retained(job) if resume else {}
    if mode == "prior":
        names.update(["transition", "reject"])
        note = load(folder / "transition", private=True)
        before = common.attest("transition", note)
        exact(before["intent"], digest(intent))
        mechanism.history_receipt(job, before["receipt"])
        if resume:
            exact(before["start"], None)
            a = common.attest("transition", load(OLD / "transition", private=True))["receipt"]
            # Rebinding regenerates commit timestamps. Verify all task, scope,
            # code and provenance fields except that local Git object ID.
            exact(before["receipt"], dict(a, commit=before["receipt"]["commit"]))
        else:
            mechanism.validate(before["start"], job["files"], job["prior"], first=True)
            result["start"] = before["start"]
        result["transition"] = digest(note)
        result["reject"] = load(folder / "reject", private=True)
        exact(result["reject"], list(mechanism.REJECT))
    for name in remaining(resume):
        row = load(folder / name, private=True)
        mechanism.validate(row, current, job["texts"][probes.HISTORY.index(name)])
        result[name] = row
    exact(sorted(f.name for f in folder.iterdir() if f.name != "close"), sorted(names))
    return result


def run(audit):
    folder = Path("/paired") if audit else common.OUT
    directory(folder)
    if not audit:
        need(not Path("/labels").exists())
        need(file(common.HERE / "monitor.py") == file(common.HERE / "pair_worker.py"))
    entries = probes.pinned()
    code = version()
    results = []
    previous = FRAGMENT
    for i, (n, v) in enumerate(mechanism.allocation("adjacent"), 1):
        subject = probes.obtain(entries, "adjacent", n)
        job = mechanism.message("adjacent", n, v, subject)
        resume = i == 1
        if resume:
            retained(job)
        intent = dict(
            version=code,
            index=i,
            n=n,
            variant=v,
            job=digest(job),
            previous=previous,
            client=demo.IMAGE,
            resume=resume,
        )
        target = folder / f"{i:02}"
        if not audit and not target.exists():
            exact(sorted(p.name for p in folder.iterdir()), [f"{x:02}" for x in range(1, i)])
            print("PAIR", i, n, v, flush=True)
            with lab.session("report") as (child, image):
                exact(image, demo.IMAGE)
                target.mkdir(mode=0o700)
                sync(folder)
                save(target / "intent", intent)
                process(child, target, job, v, intent, resume)
            value = inspect(target, job, v, intent, resume)
            save(
                target / "close",
                common.attested("paired", dict(intent=intent, result=digest(value))),
            )
            print("CLOSED", i, flush=True)
        value = inspect(target, job, v, intent, resume)
        closed = load(target / "close", private=True)
        exact(common.attest("paired", closed), dict(intent=intent, result=digest(value)))
        results.append(dict(n=n, variant=v, data=value))
        previous = digest(closed)
    exact(sorted(f.name for f in folder.iterdir()), [f"{i:02}" for i in range(1, 17)])
    print("PAIRED", len(results), previous, flush=True)
    return dict(version=code, seal=previous, rows=results)


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("pairs", "pair-audit", "score", "probe-audit"))
    paired = run(mode != "pairs")
    if mode in ("score", "probe-audit"):
        exact(mechanism.version(), ORIGINAL)
        long = mechanism.run("long", audit=True)
        scoring.summarize(mode, dict(long=long, adjacent=paired))


if __name__ == "__main__":
    common.run(main)
