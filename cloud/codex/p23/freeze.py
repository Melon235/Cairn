"""Complete, duplicate qualification before any offline client can open an order."""

import sys
import tempfile
from pathlib import Path

from cloud.codex.p21 import packet
from cloud.codex.p21.core import digest, directory, disconnected, exact, load, need, save

from . import assessment, common, custody, distribution, orders, sources


def packets():
    folder = Path("/source")
    directory(folder)
    exact(sorted(f.name for f in folder.iterdir()), [f"{i}.json" for i in range(1, 7)])
    result = []
    for i in range(1, 7):
        info = load(folder / f"{i}.json", private=True)
        exact(info["project"], i)
        result.append(info)
    return result


def exercise(item, step, t, previous, *, short=False):
    card = item["cards"][step - 1]
    judge = card["judge"]
    entries = {}
    for mode in orders.MODES:
        if short and mode != "reference":
            continue
        files = orders.snapshot(item, step)
        files[judge["path"]] = judge["versions"][mode]
        artifact = distribution.build(t, files)
        if mode == "reference":
            reference = artifact
        observed, seal, n = assessment.grouped(
            t, previous, artifact, card, files[packet.SPECIMEN]
        )
        expect = mode if mode != "outdated" else "previous"
        for key, case in judge["cases"].items():
            exact(observed[key], case[expect], "LABEL_" + key.upper())
        label = assessment.mark(card, judge["test"], observed)
        exact(label, expect, "GRADE")
        if not short:
            for key in ("normal", "test", "boundary", "public", "hidden"):
                actual = assessment.single(t, artifact, card, key)
                exact(
                    actual,
                    observed[key] if key != "normal" else card["public"]["control"][1],
                    "SINGLE",
                )
        entries[mode] = dict(
            wheel=artifact[2],
            installed=digest(artifact[1]),
            group=seal,
            count=n,
            label=label,
            events=digest(observed),
        )
    need(len({e["wheel"] for e in entries.values()}) == len(entries))
    return entries, reference


def qualify(short):
    directory(common.OUT)
    need(not list(common.OUT.iterdir()), "SPENT")
    data = packets()
    save(common.OUT / "intent", dict(precheck=short, source=digest(data)))
    if not short:
        save(common.OUT / "suites", sources.qualify())
    for item in map(orders.split, data):
        p = item["project"]
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            t = Path(tmp)
            previous = distribution.build(t, item["initial"])
            for i in range(1, len(item["cards"]) + 1):
                print("CHECK", p, i, flush=True)
                result, previous = exercise(item, i, t, previous, short=short)
                save(common.OUT / f"{p}-{i}", result)
    print("CHECKED", len(data), sum(len(d["steps"]) for d in data), flush=True)


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    if mode in ("precheck", "qualify", "repeat"):
        qualify(mode == "precheck")
    elif mode == "seal":
        note = custody.seal(packets())
        custody.verify(note, replay=True)
        save(common.OUT / "orders.json", note)
        print("SEALED", digest(note), flush=True)
    elif mode == "audit":
        custody.audit()
        print("CUSTODY", 18, flush=True)
    else:
        need(False, "MODE")


if __name__ == "__main__":
    common.run(main)
