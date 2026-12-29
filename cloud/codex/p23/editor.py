"""Integrated read, public tests, edit and retest on the frozen public example only."""

import sys
import time
from pathlib import Path

from cloud.codex.p15b.common import send
from cloud.codex.p20.p21 import costs
from cloud.codex.p21 import installer
from cloud.codex.p21.core import HASH, digest, disconnected, exact, file, load, need, raw, save

from . import anchor, ask, assessment, common, counter, demo, lab, ordinary, plan, series

SOURCE = "public_test"
EXTRA = "installed_example"
PURPOSE = "edit_exercise"


def program():
    dependencies = (
        "editor.sh",
        "editor.mjs",
        "editor.py",
        "editor_worker.py",
        "assessment.py",
        "distribution.py",
        "orders.py",
        "supervise.py",
    )
    return digest([ask.program(), anchor.OPTIONAL, common.fingerprint(dependencies)])


def script(extra, path, replacement):
    need(type(extra) is bool)
    checks = [(SOURCE, dict(reference="current"))]
    if extra:
        checks.append((EXTRA, dict(reference="current")))
    return [
        ("read", dict(file_path=path)),
        *checks,
        ("write", dict(file_path=path, content=replacement)),
        *checks,
        ("end", {}),
    ]


def reply(action):
    return ([], "DONE") if action[0] == "end" else ([action], "")


def tools(extra):
    return sorted(["read", "write", SOURCE] + ([EXTRA] if extra else []))


def validate(message, *, before, after, extra, index, action, observed, seen, total):
    need(type(index) is int and index == len(seen) + 1 <= plan.LIMITS["requests"])
    need(HASH.fullmatch(message["request"]) and message["request"] not in seen)
    size = message["size"]
    out = reply(action)
    need(type(size) is int and 0 < size <= plan.LIMITS["request_bytes"])
    length = len(raw(out))
    need(0 < length <= plan.LIMITS["reply"])
    expected = dict(
        index=index,
        request=message["request"],
        size=size,
        tools=tools(extra),
        tree=after if index > 3 + int(extra) else before,
        seen=observed,
        reply=digest(out),
        out=length,
    )
    exact(message, expected, "WRONG_TURN")
    amount = costs.total((size, 0, length))
    need(0 < amount <= counter.guard("four", total, 0))
    return total + amount


def check(files, brief, public, name):
    if name == SOURCE:
        outcome = ordinary.run(files, brief, public["command"])
        return outcome["passed"], outcome
    exact(name, EXTRA)
    outcome = assessment.development(files, public)
    return outcome["example"], outcome


def protocol(folder, arm, child, total, seed):
    # A fresh native editor starts at the exact first draft of the previous
    # public exercise. Neither recall nor the two trial batches is dispatched.
    extra = arm in "VB"
    (initial, brief, _), (revised, _, _) = ask.inputs()
    path = series.step(brief)
    exact(initial | {path: revised[path]}, revised)
    public = demo.example()[3]
    hashes = [digest(common.hashes(t)) for t in (initial, revised)]
    need(hashes[0] != hashes[1])
    actions = script(extra, path, revised[path])
    if child:
        send(
            dict(files=initial, path=path, extra=extra, replacement=revised[path]), child.stdin
        )
    start = time.monotonic()
    files = initial
    seen = []
    messages = []
    checks = []
    status = None
    emitted = 0
    edited = False
    expected_names = set()

    def record(label, kind):
        expected_names.add(label)
        if child:
            save(folder / label, installer.line(child, 120))
        row = load(folder / label, private=True)
        exact(sorted(row), ["kind", "payload"])
        exact(row["kind"], kind)
        return row["payload"]

    for index, action in enumerate(actions, 1):
        if child:
            need(time.monotonic() - start < plan.LIMITS["seconds"])
        msg = record(f"m{index}", "message")
        total = validate(
            msg,
            before=hashes[0],
            after=hashes[1],
            extra=extra,
            index=index,
            action=action,
            observed=status,
            seen=seen,
            total=total,
        )
        messages.append(msg)
        seen.append(msg["request"])
        emitted += msg["out"]
        need(emitted <= plan.LIMITS["output"])
        if child:
            send(digest(msg), child.stdin)
        name = action[0]
        if name in (SOURCE, EXTRA):
            request = record(f"q{index}", "test")
            tree = digest(common.hashes(files))
            exact(request, dict(tree=tree, tool=name, reference="current"), "STALE_CHECK")
            passed, proof = check(files, brief, public, name)
            exact(passed, edited)
            outcome = dict(tree=tree, tool=name, passed=passed, result=digest(proof))
            label = f"v{index}"
            expected_names.add(label)
            if child:
                save(folder / label, outcome)
            exact(load(folder / label, private=True), outcome)
            checks.append(outcome)
            status = "PASS" if passed else "FAIL"
            if child:
                send(dict(tree=tree, tool=name, passed=passed), child.stdin)
        elif name == "write":
            need(not edited and status == "FAIL")
            files = revised
            edited = True
            status = None
        elif name == "end":
            need(edited and status == "PASS")
        else:
            exact(name, "read")
    ending = record("completed", "completed")
    exact(ending, dict(tree=hashes[-1], messages=digest(messages)))
    exact(sorted(p.name for p in folder.iterdir()), sorted(expected_names))
    return dict(
        arm=arm,
        seed=seed,
        requests=len(messages),
        events=digest(messages),
        trees=hashes,
        checks=checks,
    ), total


def summary(note):
    data = common.attest(PURPOSE, note)
    rows = data["records"]
    four = load(common.HERE / "four.json")
    exact(digest(four), anchor.FOUR)
    exact(load(common.HERE / "optional.json")["payload"]["program"], ask.program())
    first, last = [digest(common.hashes(p[0])) for p in ask.inputs()]
    need(first != last)
    outcomes = {}
    for arm, old, row in zip(plan.ARMS, four["records"], rows, strict=True):
        extra = arm in "VB"
        checks = row["checks"]
        need(HASH.fullmatch(row["events"]))
        exact(old["arm"], arm)
        exact(
            row,
            dict(
                arm=arm,
                seed=old["root"],
                requests=5 + 2 * int(extra),
                events=row["events"],
                trees=[first, last],
                checks=checks,
            ),
        )
        order = [
            (name, yes)
            for yes in (False, True)
            for name in ([SOURCE, EXTRA] if extra else [SOURCE])
        ]
        for check_row, (name, yes) in zip(checks, order, strict=True):
            value = outcomes.setdefault((name, yes), check_row["result"])
            need(HASH.fullmatch(value))
            exact(
                check_row,
                dict(tree=last if yes else first, tool=name, passed=yes, result=value),
            )
    need(len(set(outcomes.values())) == 4)
    exact(data, dict(program=program(), records=rows, account=0, provider=0))
    return dict(
        profiles=4,
        loopback=24,
        source=8,
        installed=4,
        edits=4,
        single_session=True,
        inside_trials=False,
        live=False,
    )


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("exercise", "audit", "smoke"))
    audit = mode == "audit"
    need(
        not any(
            Path(k).exists() for k in ("/hub", "/ipc", "/vault", "/book", "/grades", "/witness")
        )
    )
    need(file(common.HERE / "client.py") == file(common.HERE / "editor_worker.py"))
    four = ask.four()
    optional = load(common.HERE / "optional.json")
    exact(digest(optional), anchor.OPTIONAL)
    ask.summary(optional)
    root = common.OUT
    arms = "NV" if mode == "smoke" else plan.ARMS
    identity = dict(program=program(), arms=arms)
    if not audit:
        exact(list(root.iterdir()), [], "SPENT")
        save(root / "intent", identity)
    exact(load(root / "intent", private=True), identity)
    rows = []
    total = 0
    for arm in arms:
        folder = root / arm
        seed = four["records"][plan.ARMS.index(arm)]["root"]
        if audit:
            row, total = protocol(folder, arm, None, total, seed)
        else:
            folder.mkdir(mode=0o700)
            with lab.session("native") as (child, image):
                exact(image, demo.IMAGE)
                row, total = protocol(folder, arm, child, total, seed)
        rows.append(row)
        print("EDITOR", arm, row["requests"], len(row["checks"]), "FAIL EDIT PASS", flush=True)
    if mode == "smoke":
        return
    result = dict(program=identity["program"], records=rows, account=0, provider=0)
    if not audit:
        save(root / "proof", common.attested(PURPOSE, result))
    note = load(root / "proof", private=True)
    exact(note["payload"], result)
    exact(sorted(p.name for p in root.iterdir()), sorted([*arms, "intent", "proof"]))
    if audit:
        exact(note, load(common.HERE / "editing.json"))
    print("EDITING", digest(note), summary(note), flush=True)


if __name__ == "__main__":
    common.run(main)
