"""Unlabelled collection with immutable per-client checkpoints. No billing or provider."""

import base64
import sys
from pathlib import Path

from cairn.context import TaskScope
from cairn.safety import canonical
from cairn_continuity.handover import Change, Receipt, concepts
from cloud.codex.p15b.common import send
from cloud.codex.p21 import installer
from cloud.codex.p21.core import (
    HASH,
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
from cloud.codex.p22 import opening

from . import common, demo, lab, probes

METHODS = ("candidate", "guided", "strict", "report")
REJECT = (
    "changed",
    "step",
    "arm",
    "batch",
    "line",
    "workspace",
    "project",
    "revision",
    "head",
    "read",
    "dirty",
    "stale",
)
CODE = (
    "anchor.py",
    "monitor.py",
    "recall.py",
    "mechanism.py",
    "probes.py",
    "lab.py",
    "lab.sh",
    "scoring.py",
)


def version():
    # Bind only the two pre-observation statements, independent of later outcomes.
    from .anchor import FOUR, PROBES

    code = common.fingerprint([k for k in CODE if k != "anchor.py"])
    exact(sha(file(common.HERE / "four.json")), FOUR)
    return digest([FOUR, PROBES, code, common.inputs(), demo.IMAGE])


def allocation(kind):
    if kind == "long":
        return [(n, t) for t in probes.TYPES for n in range(1, 9)]
    exact(kind, "adjacent")
    return [(n, v) for n in range(1, 9) for v in probes.CONDITIONS[:: 1 if n % 2 else -1]]


def message(kind, n, variant, subject):
    if kind == "long":
        return dict(
            files={
                k: base64.b64encode(v.encode()).decode() for k, v in subject["files"].items()
            },
            tree=digest(common.hashes(subject["files"])),
            scope="app",
            task=subject["texts"][probes.TYPES.index(variant)],
        )
    job = dict(line="history" + str(n), texts=subject["texts"])
    if variant == "fresh":
        return dict(**job, files=subject["seed"] | subject["change"])
    exact(variant, "prior")
    return dict(**job, files=subject["seed"], change=subject["change"], prior=subject["prior"])


def validate(obs, tree, text, *, page=False, first=False):
    exact(obs["input"], digest(text))
    exact(obs["arm"], "G")
    lookup = {sha(p.encode()): p for p in tree}
    for method in METHODS[:2] if first else METHODS:
        layer = obs[method]
        exact(sorted(layer), ["candidates", "size", "view"])
        size = layer["size"]
        need(type(size) is int and 0 < size <= 3672 and HASH.fullmatch(layer["view"]))
        ids = [v[0] for v in layer["candidates"]]
        need(len(ids) == len(set(ids)) <= 8 and set(ids) <= lookup.keys())
        if method == "candidate":
            need(len(ids) <= 3, "RANK_LIMIT")
        need(sum(v for _, v in layer["candidates"]) < size)
        need(all(type(v) is int and v > 0 for _, v in layer["candidates"]))
    answers = obs["candidate"]["candidates"]
    opened = obs["opened"]
    exact(
        [obs["detail"], obs["messages"], len(opened)],
        [int(bool(answers)), 3 if answers else 1, int(bool(answers))],
    )
    if page:
        opening.validate(obs, {k: v.encode() for k, v in tree.items()})
    elif answers:
        path = answers[0][0]
        exact(opened, [[path, sha(tree[lookup[path]].encode())]])
    need(obs["shown"] in (0, 1) and obs["shown"] >= obs["detail"])


def history_receipt(job, payload):
    first = Receipt.model_validate(payload)
    (target,) = job["change"]
    expected = Receipt(
        batch="mechanism",
        line=job["line"],
        arm="G",
        step=1,
        project="subject",
        workspace="p17",
        scope_sha256=sha(canonical(TaskScope())),
        commit=first.commit,
        result="ACCEPTED",
        delivery_sha256=digest(job["change"]),
        topics=concepts(job["prior"]),
        changes=(Change(path=target, content=sha(job["change"][target].encode())),),
        primary=target,
    )
    exact(payload, expected.model_dump(mode="json"))
    return sha(canonical(expected))


def observe_one(child, folder, job, kind, variant, intent):
    send(job, child.stdin)
    if kind == "long":
        response = installer.line(child, 360)
        exact(response["status"], "OK", "OBSERVATION")
        save(folder / "sample", response["row"])
        send("NEXT", child.stdin)
    else:
        if variant == "prior":
            before = installer.line(child, 360)
            validate(before["start"], job["files"], job["prior"], first=True)
            commitment = history_receipt(job, before["receipt"])
            note = common.attested("transition", dict(intent=digest(intent), **before))
            save(folder / "transition", note)
            exact(
                common.attest("transition", load(folder / "transition", private=True)),
                note["payload"],
            )
            send(commitment, child.stdin)
        for task in probes.HISTORY:
            save(folder / task, installer.line(child, 360))
            send("NEXT", child.stdin)
        if variant == "prior":
            save(folder / "reject", installer.line(child, 360))
            send("NEXT", child.stdin)
    exact(installer.line(child), "SEALED")


def check_one(folder, job, kind, variant, subject, intent):
    directory(folder)
    read_names = set()

    def read(key):
        read_names.add(key)
        return load(folder / key, private=True)

    exact(read("intent"), intent)
    if kind == "long":
        row = read("sample")
        validate(row, subject["files"], job["task"], page=True)
        result = {"row": row}
    else:
        result = {}
        current = subject["seed"] | subject["change"]
        if variant == "prior":
            transition = read("transition")
            before = common.attest("transition", transition)
            exact(before["intent"], digest(intent))
            history_receipt(job, before["receipt"])
            validate(before["start"], job["files"], job["prior"], first=True)
            result["start"] = before["start"]
            result["transition"] = digest(transition)
            result["reject"] = read("reject")
            exact(result["reject"], list(REJECT))
        for name, text in zip(probes.HISTORY, job["texts"], strict=True):
            row = read(name)
            validate(row, current, text)
            result[name] = row
    exact(sorted(p.name for p in folder.iterdir() if p.name != "close"), sorted(read_names))
    return result


def run(kind, *, audit=False):
    code = version()
    records = probes.pinned()
    folder = Path("/" + kind) if audit else common.OUT
    directory(folder)
    need(audit or not Path("/labels").exists())
    items = []
    previous = ZERO
    for i, (n, variant) in enumerate(allocation(kind), 1):
        subject = probes.obtain(records, kind, n)
        job = message(kind, n, variant, subject)
        intent = dict(
            version=code,
            kind=kind,
            n=n,
            variant=variant,
            index=i,
            job=digest(job),
            previous=previous,
            client=demo.IMAGE,
        )
        target = folder / f"{i:02}"
        if not audit and not target.exists():
            exact(sorted(d.name for d in folder.iterdir()), [f"{j:02}" for j in range(1, i)])
            print("START", kind, i, n, variant, flush=True)
            with lab.session("report" if kind == "long" else "history") as (child, image):
                exact(image, demo.IMAGE)
                target.mkdir(mode=0o700)
                sync(folder)
                save(target / "intent", intent)
                observe_one(child, target, job, kind, variant, intent)
            result = check_one(target, job, kind, variant, subject, intent)
            close = common.attested("observation", dict(intent=intent, result=digest(result)))
            save(target / "close", close)
            print("CLOSED", kind, i, flush=True)
        result = check_one(target, job, kind, variant, subject, intent)
        note = load(target / "close", private=True)
        exact(common.attest("observation", note), dict(intent=intent, result=digest(result)))
        previous = digest(note)
        items.append(dict(n=n, variant=variant, data=result))
    exact(
        sorted(d.name for d in folder.iterdir()), [f"{j:02}" for j in range(1, len(items) + 1)]
    )
    print("VERIFIED", kind, len(items), previous, flush=True)
    return dict(version=code, rows=items, seal=previous)


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    if mode in probes.KINDS:
        run(mode)
    else:
        from . import scoring

        need(mode in ("score", "probe-audit"))
        # Validate every observation before opening any scoring file.
        data = {kind: run(kind, audit=True) for kind in probes.KINDS}
        scoring.summarize(mode, data)


if __name__ == "__main__":
    common.run(main)
