"""Separate four-profile check of an optional public source test. No trial authority."""

import sys
from pathlib import Path

from cloud.codex.p15b.common import send
from cloud.codex.p20.p21 import costs
from cloud.codex.p21 import installer, packet
from cloud.codex.p21.core import HASH, digest, disconnected, exact, file, load, need, raw, save

from . import anchor, common, counter, demo, lab, ordinary, plan, series

HOST = Path("/audit")
STEPS = ("message", "request", "message", "checked")
ACTIONS = (([("public_test", dict(reference="current"))], ""), ([], "DONE"))


def program():
    return digest(
        [
            common.inputs(),
            common.fingerprint(
                [
                    "ask.sh",
                    "ask.py",
                    "ask.mjs",
                    "ask_worker.py",
                    "ordinary.py",
                    "series.py",
                    "wire.py",
                    "counter.py",
                    "lab.py",
                    "demo.py",
                ]
            ),
            demo.IMAGE,
            anchor.FOUR,
        ]
    )


def inputs():
    seed, brief, fixture, public = demo.example()
    tree = series.inputs(seed, brief, [])
    return [
        (
            tree | {packet.SPECIMEN: fixture["test"], series.step(brief): fixture[key]},
            brief,
            public["command"],
        )
        for key in ("first", "revision")
    ]


def four():
    listing = load(common.HERE / "four.json")
    exact(digest(listing), anchor.FOUR)
    exact(listing["image"], demo.IMAGE)
    trees = [inp[0] for inp in inputs()]
    for i, (arm, row) in enumerate(zip(plan.ARMS, listing["records"], strict=True), 1):
        exact(row["arm"], arm)
        record = common.attest("closed", load(HOST / f"{i:02}" / "closed", private=True))
        exact(digest(record), row["root"])
        exact(len(record["drafts"]), 2 if arm in "VB" else 1)
        for j, draft in enumerate(record["drafts"]):
            seed, brief, _, _ = demo.example()
            exact(series.inputs(seed, brief, []) | draft["delta"], trees[j])
    return listing


def judge(k, payload, tree, passed, messages, total):
    need(type(k) is int and 0 <= k < len(STEPS))
    exact(len(messages), (k + 1) // 2)
    need(passed is None if k < 2 else type(passed) is bool)
    if k == 1:
        exact(payload, dict(tree=tree, reference="current"), "REQUEST")
    elif k == 3:
        exact(
            payload,
            dict(tree=tree, seen="PASS" if passed else "FAIL", messages=digest(messages)),
        )
    else:
        i = len(messages)
        exact(k, 2 * i)
        need(HASH.fullmatch(payload["request"]) and type(payload["size"]) is int)
        need(0 < payload["size"] <= plan.LIMITS["request_bytes"])
        action = ACTIONS[i]
        exact(
            payload,
            dict(
                tree=tree,
                index=i + 1,
                request=payload["request"],
                size=payload["size"],
                reply=digest(action),
                out=len(raw(action)),
            ),
        )
        amount = costs.total((payload["size"], 0, payload["out"]))
        need(0 < amount <= counter.guard("four", total, 0))
        messages.append(payload)
        total += amount
    return total


def roundtrip(base, item, child, total):
    files, brief, command = item
    tree = digest(common.hashes(files))
    if child:
        send(files, child.stdin)
    passed = None
    messages = []
    for i, kind in enumerate(STEPS):
        event = base / f"{i}"
        if child:
            save(event, installer.line(child))
        row = load(event, private=True)
        exact(sorted(row), ["kind", "payload"])
        exact(row["kind"], kind)
        payload = row["payload"]
        total = judge(i, payload, tree, passed, messages, total)
        if kind == "request":
            # The socket carries only a fixed selector. No submitted path, code,
            # result or arguments are ever used to construct the test command.
            result = ordinary.run(files, brief, command)
            exact(result["tree"], tree)
            passed = result["passed"]
            if child:
                save(base / "outcome", result)
                send(dict(tree=tree, passed=passed), child.stdin)
            exact(load(base / "outcome", private=True), result)
        elif child and kind == "message":
            send(digest(payload), child.stdin)
    exact(sorted(p.name for p in base.iterdir()), ["0", "1", "2", "3", "outcome"])
    return dict(tree=tree, passed=passed, messages=digest(messages)), total


def summary(note):
    body = common.attest("public_tool", note)
    rows = body["records"]
    shape = [digest(common.hashes(t[0])) for t in inputs()]
    for row, arm in zip(rows, plan.ARMS, strict=True):
        exact(sorted(row), ["arm", "checks"])
        exact(row["arm"], arm)
        exact([q["tree"] for q in row["checks"]], shape)
        exact([q["passed"] for q in row["checks"]], [False, True])
        for q in row["checks"]:
            exact(sorted(q), ["messages", "passed", "tree"])
            need(HASH.fullmatch(q["messages"]))
    exact(
        body,
        dict(
            program=program(), records=rows, loopback=16, invocations=8, account=0, provider=0
        ),
    )
    return dict(profiles=4, checks=8, loopback=16, standalone=True, inside_trials=False)


def replay(folder, child, total):
    rows = []
    for i, item in enumerate(inputs()):
        base = folder / str(i)
        if child:
            base.mkdir(mode=0o700)
        row, total = roundtrip(base, item, child, total)
        exact(row["passed"], bool(i))
        rows.append(row)
    exact(sorted(p.name for p in folder.iterdir()), ["0", "1"])
    return rows, total


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("exercise", "audit", "smoke"))
    audit = mode == "audit"
    need(not any(Path(p).exists() for p in ("/hub", "/ipc", "/vault", "/book", "/grades")))
    need(
        file(common.HERE / "client.py") == file(common.HERE / "ask_worker.py"), "WRONG_PROFILE"
    )
    four()
    root = common.OUT
    code = program()
    arms = plan.ARMS[:1] if mode == "smoke" else plan.ARMS
    if not audit:
        exact(list(root.iterdir()), [])
        save(root / "intent", dict(code=code, arms=arms))
    exact(load(root / "intent", private=True), dict(code=code, arms=arms))
    rows = []
    total = 0
    for arm in arms:
        folder = root / arm
        if audit:
            checks, total = replay(folder, None, total)
        else:
            folder.mkdir(mode=0o700)
            with lab.session("native") as (child, image):
                exact(image, demo.IMAGE)
                checks, total = replay(folder, child, total)
        rows.append(dict(arm=arm, checks=checks))
        print("OPTIONAL_SOURCE", arm, "FAIL PASS", flush=True)
    if mode == "smoke":
        return
    body = dict(program=code, records=rows, loopback=16, invocations=8, account=0, provider=0)
    if not audit:
        save(root / "proof", common.attested("public_tool", body))
    note = load(root / "proof", private=True)
    exact(note["payload"], body)
    exact(sorted(v.name for v in root.iterdir()), sorted([*arms, "intent", "proof"]))
    if audit:
        exact(note, load(common.HERE / "optional.json"))
    print("SOURCE_TOOL", digest(note), summary(note), flush=True)


if __name__ == "__main__":
    common.run(main)
