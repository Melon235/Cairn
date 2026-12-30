"""Independent read-only reconciliation of closed prefixes while later work is running."""

import sys
from pathlib import Path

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
)
from cloud.codex.p23 import common

from . import assign, lock, material, modify, plan, policy, witness

CUTS = (24, 48, 72, 96)
ANCHORS = Path("/anchors")


def version():
    return digest(
        [
            policy.CONTROLLER,
            {n: sha(file(material.HERE / n)) for n in ("checkpoints.py", "checkpoints.sh")},
        ]
    )


def examine(n, pins, last, parallel, spent):
    """Recreate the exact claim without calling the issuer or entering a participant."""
    triple = plan.edits()[n - 1]
    cell = assign.cell("edits", n, triple)
    assignment = assign.issue(pins, cell, policy.CONTROLLER)
    token = assign.actor(assignment).session
    claim = dict(
        cell=cell,
        job=digest(assignment),
        session=token,
        code=policy.CONTROLLER,
        previous=last,
        last_witness=parallel,
        spent=spent,
        reserve=witness.guard(spent),
        image=lock.IMAGE,
    )
    receipt, payment, end, _ = modify.read(modify.OUT / f"{n:02}", claim, assignment)
    exact([end["usage"]["provider_requests"], end["usage"]["actual_nusd"]], [0, 0])
    return token, receipt, payment, end["cumulative"]


def audit(notes):
    exact(len(notes), len(CUTS))
    previous = ZERO
    seen = {previous}
    cost = 0
    for cut, note in zip(CUTS, notes, strict=True):
        data = common.attest("p24-cut", note)
        exact(
            sorted(data),
            sorted("positions version previous controller tail witness shadow".split()),
        )
        exact(
            [data["positions"], data["version"], data["previous"], data["controller"]],
            [cut, version(), previous, policy.CONTROLLER],
        )
        for k in ("tail", "witness"):
            key = data[k]
            need(HASH.fullmatch(key) and key not in seen)
            seen.add(key)
        need(type(data["shadow"]) is int and cost < data["shadow"] <= plan.BUDGET)
        previous = digest(note)
        cost = data["shadow"]
    return notes[-1]["payload"]


def capture(limit, *, create):
    need(limit in CUTS)
    exact(modify.version(), policy.CONTROLLER)
    need(
        not any(
            Path("/" + k).exists()
            for k in ("labels", "grade", "repeat", "builders", "hub", "ipc")
        )
    )
    for path in (modify.OUT, modify.METER, ANCHORS):
        directory(path)
    pins = assign.pinned()
    last = parallel = previous = ZERO
    spent = 0
    seen = set()
    notes = []
    for n in range(1, limit + 1):
        session, last, parallel, spent = examine(n, pins, last, parallel, spent)
        need(session not in seen, "DUPLICATE")
        seen.add(session)
        if n not in CUTS:
            continue
        entry = dict(
            positions=n,
            version=version(),
            previous=previous,
            controller=policy.CONTROLLER,
            tail=last,
            witness=parallel,
            shadow=spent,
        )
        path = ANCHORS / str(n)
        if not path.exists():
            need(create and n == limit, "MISSING_PREFIX")
            save(path, common.attested("p24-cut", entry))
        note = load(path, private=True)
        exact(common.attest("p24-cut", note), entry)
        previous = digest(note)
        notes.append(note)
        print("RECONCILED_PREFIX", n, previous, flush=True)
    if limit == CUTS[-1]:
        audit(notes)
        path = ANCHORS / "checkpoints.json"
        if not path.exists():
            need(create)
            save(path, common.attested("p24-prefixes", notes))
        cert = load(path, private=True)
        exact(common.attest("p24-prefixes", cert), notes)
        exact(sorted(p.name for p in ANCHORS.iterdir()), sorted([*map(str, CUTS), path.name]))
        print("ALL_PREFIXES", digest(cert), flush=True)
    exact(modify.version(), policy.CONTROLLER)


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    modes = {f"mark{n}": n for n in CUTS}
    if mode == "audit":
        capture(96, create=False)
    else:
        need(mode in modes)
        capture(modes[mode], create=True)


if __name__ == "__main__":
    common.run(main)
