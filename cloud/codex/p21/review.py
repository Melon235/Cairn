"""Collect before revealing answer keys. Never let the observer see the vault."""

import sys
from pathlib import Path

from cloud.codex.p15b.common import send

from . import custody, installer, packet
from .core import (
    HASH,
    HERE,
    ZERO,
    digest,
    directory,
    disconnected,
    exact,
    file,
    isolated_main,
    load,
    need,
    save,
    sha,
)

ROUTES = {"ABSENT", "AMBIGUOUS", "ENTRY", "MATCH", "SYMBOL"}
READER = Path("/reader")
RESULTS = Path("/output")
BFILES = [
    "readers.py",
    "installer.py",
    "hub.py",
    "review.py",
    "review.sh",
    "metrics.py",
    "seal.json",
]


# Both runs of the separate non-scoring smoke fixture had these exact values.
TESTS = "af02d25ed2e695133d15cbc45274cc838dfbf67b3fea2e8de35db72267d4f4c6"
SEAL = "89200cc965d0995cc86d5d9f6b6afa0db831f424261a8f8e94439f0dd2b61227"


def build_spec():
    old = load(HERE.parent / "p20/rehearsal.json")["memory"]
    return dict(files=3546, product=old["environment"], wheel=old["wheel"], tests=TESTS)


def version():
    return digest([packet.fingerprint(), {p: sha(file(HERE / p)) for p in BFILES}])


# Archival exception for the exact six-line transcript captured before the
# per-line scorer repair. It does not authorize new records under the old code.
COLLECTOR = "e29f279f69059c963fe4c34c15ad7108821c5e84dbfcf799bb639a27ab7f65d0"
CHAIN = "239666a350c9a41bf388a02ba1a3d91545bc98b7450b22819769e036a3a59aba"


def recorded_version(marker):
    if marker["code"] == COLLECTOR:
        exact(marker["chain"], CHAIN, "ARCHIVE")
        return COLLECTOR
    exact(marker["code"], version(), "UNREGISTERED")
    return marker["code"]


def smoke():
    subject = {
        "files": {
            packet.MANIFEST: '[project.scripts]\nclock = "clock:main"\n',
            "app/clock.py": "def main(): return 2\n\ndef load_clock(): return 11\n",
            "app/usage.py": "def describe(): return 7\n",
        },
        "texts": [
            "Extend the clock command.",
            "查找 absent_item 的定义。",
            "Locate load_clock.",
        ],
    }
    records, identity = collect(subject)
    print("SMOKE", len(records), sum(d["messages"] for d in records), identity, flush=True)


def arm(index):
    return ("G", "B", "B", "G")[index % 4]


def valid(obs, subject, i):
    tag = arm(i)
    exact(sorted(obs), sorted("arm input route messages detail shown guided handoff".split()))
    exact(obs["input"], digest(subject["texts"][i // 2]))
    exact(obs["arm"], tag)
    need(obs["route"] in ROUTES)
    valid_files = {sha(n.encode()) for n in subject["files"] if n.endswith(".py")}
    for mode in ("handoff", "guided"):
        data = obs[mode]
        exact(sorted(data), ["candidates", "size", "view"])
        need(
            type(data["size"]) is int and 0 < data["size"] <= packet.policy()["max_bytes"][tag]
        )
        need(HASH.fullmatch(data["view"]))
        names = [p for p, size in data["candidates"]]
        need(
            len(names) == len(set(names)) <= (3 if mode == "handoff" else 8)
            and set(names) <= valid_files
        )
        need(all(type(n) is int and n > 0 for _, n in data["candidates"]))
        need(sum(n for _, n in data["candidates"]) < data["size"])
    details = bool(obs["handoff"]["candidates"])
    need(details == (obs["route"] not in {"ABSENT", "AMBIGUOUS"}))
    exact(
        [obs[k] for k in ["messages", "shown", "detail"]],
        [1 + int(details), int(details or tag == "B"), int(details)],
    )


def collect(subject):
    need(set(subject) == {"texts", "files"})
    rows = []
    with installer.session("readers") as (child, build):
        exact(build, build_spec(), "BUILD_DRIFT")
        send(subject, child.stdin)
        for i in range(2 * len(subject["texts"])):
            obs = installer.line(child, 100)
            valid(obs, subject, i)
            rows.append(obs)
        exact(installer.line(child), "SEALED")
    return rows, build


def observations(folder, reader, *, capture):
    directory(folder)
    directory(reader)
    exact(digest(load(HERE / "seal.json")), SEAL, "UNPINNED")
    scope = custody.public()
    code = (
        version() if capture else recorded_version(load(folder / "closed.json", private=True))
    )
    tail = ZERO
    installation = None
    records = []
    for n in packet.LINES:
        label = f"{n}.json"
        subject = custody.extract(scope, reader, "reader", label)
        need(len(subject["texts"]) == 15 and len(subject["files"]) == 7)
        path = folder / label
        context = dict(code=code, line=n, previous=tail, input=scope["reader/" + label])
        if capture:
            print("BEGIN_REVIEW", n, flush=True)
            rows, build = collect(subject)
            need(version() == code)
            save(path, context | dict(rows=rows, build=build))
        data = load(path, private=True)
        exact(data, context | dict(rows=data["rows"], build=data["build"]))
        if installation is None:
            installation = data["build"]
        exact(data["build"], installation, "COLD_INSTALL")
        exact(installation, build_spec())
        need(len(data["rows"]) == 30)
        for i, row in enumerate(data["rows"]):
            valid(row, subject, i)
        records.append(data["rows"])
        tail = digest(data)
        if capture:
            print("RECORDED", n, len(data["rows"]), tail[:12], flush=True)
    marker = dict(code=code, chain=tail, subjects=6, observations=180, build=installation)
    end = folder / "closed.json"
    if capture:
        save(end, marker)
    exact(load(end, private=True), marker)
    exact(
        sorted(p.name for p in folder.iterdir()),
        [f"{n}.json" for n in packet.LINES] + ["closed.json"],
    )
    return records, marker


def main():
    (mode,) = sys.argv[1:]
    disconnected()
    custody.baseline()
    if mode == "smoke":
        smoke()
    elif mode == "collect":
        need(not list(RESULTS.iterdir()), "PRESERVE")
        _, marker = observations(RESULTS, READER, capture=True)
        print("FINISHED", marker["chain"], flush=True)
    else:
        from . import metrics

        need(mode in {"score", "audit"})
        records, marker = observations(Path("/sealed"), READER, capture=False)
        metrics.compare(records, marker, mode)
    print("CLEAN", flush=True)


if __name__ == "__main__":
    isolated_main(main)
