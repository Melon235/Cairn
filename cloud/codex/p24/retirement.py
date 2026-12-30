"""A one-incident record. It never closes, resets, or reissues the attempted order."""

import os
from pathlib import Path

from cloud.codex.p21.core import digest, directory, exact, load, need, save
from cloud.codex.p23 import common

from . import assign, checkpoints, lock, modify, plan, policy, witness

PREFIX = 78
STOPPED = PREFIX + 1
ORIGINAL = Path("/original")
COUNTERS = Path("/counters")
RETIREMENT = Path("/retirement")
CLAIM = "7fc7fbc4be27d1e4c34b7f890333c9d6ff3348ed24b6df42994b61f792fb0cb3"
OPEN = "0af5240ee07837382b94d42560b0d0419a08e996a4c776c914af8be29c72f670"
PREFIX_TAIL = "74fd92ba1ab782e6f96c2303226f7141376be558e7e025435f0053df9e40b27e"
PREFIX_METER = "9e88b400ab2876541599fb8b96403641499dd56113794a618365a50af7e921b6"
SPENT = 709258200
# Corroboration from the service's filtered event stream, not remote attestation.
DOCKER = dict(
    container_hash="e8b391c17feb26cfc7b5c739ff3d10a7652b9f2b44bf6fa916f89ca7dad45376",
    events=[["create", 1798615544341597815], ["destroy", 1798615545325479156]],
)
CUTS = (
    "dd9e400e6aa59b4aa984a7319c94a35b66fdf60392297dfe68a4da1fc7cf23da",
    "a137edc9bbc9a80f3fc633912eac6b2d4692ec9553f89ce92ca5668db8de99ef",
    "4d4c4b188077eca56f6d71d5888a2fdf9d1b05114f39c83fff0f2e18c358bc70",
)


def listing(folder, expected):
    directory(folder)
    exact(sorted(p.name for p in folder.iterdir()), sorted(expected), "EXTRA_OR_MISSING")


def positions(n):
    return [f"{i:02}" for i in range(1, n + 1)]


def prefix_source():
    for root, view in [(ORIGINAL, modify.OUT), (COUNTERS, modify.METER)]:
        listing(root, positions(STOPPED))
        need(not os.access(root, os.W_OK))
        directory(view)
        for name in positions(PREFIX):
            old = root / name
            new = view / name
            directory(old)
            directory(new)
            need(old.samefile(new) and not os.access(new, os.W_OK), "OVERLAY")
    listing(checkpoints.ANCHORS, [str(n) for n in checkpoints.CUTS[:-1]])


def anchor(n, previous, tail, parallel, spent):
    note = load(checkpoints.ANCHORS / str(n), private=True)
    exact(digest(note), CUTS[checkpoints.CUTS.index(n)])
    exact(
        common.attest("p24-cut", note),
        dict(
            positions=n,
            version=checkpoints.version(),
            previous=previous,
            controller=policy.CONTROLLER,
            tail=tail,
            witness=parallel,
            shadow=spent,
        ),
    )
    return note


def fixed():
    return dict(
        controller=policy.CONTROLLER,
        closed=PREFIX,
        tail=PREFIX_TAIL,
        witness=PREFIX_METER,
        prefix=list(CUTS),
        spent=SPENT,
        slot=STOPPED,
        claim=CLAIM,
        opening=OPEN,
        reserve=plan.RESERVE,
        events=0,
        delivered=False,
        retired=True,
        reissue=False,
        reason="DATABASE_BEFORE_CLIENT",
        docker=DOCKER,
    )


def opening(folder, meter, expected):
    listing(folder, ["intent", "opening"])
    listing(meter, ["00"])
    claim = load(folder / "intent", private=True)
    proof = load(meter / "00", private=True)
    exact(claim, expected)
    exact(digest(claim), CLAIM)
    exact(load(folder / "opening", private=True), OPEN)
    exact(digest(proof), OPEN)
    exact(common.attest("p24-counter", proof), dict(index=0, previous=CLAIM, value=expected))
    exact(
        [claim[k] for k in ("previous", "last_witness", "spent")],
        [PREFIX_TAIL, PREFIX_METER, SPENT],
    )
    return claim["session"]


def verify(pins, last, parallel, spent, *, create=False):
    exact([last, parallel, spent], [PREFIX_TAIL, PREFIX_METER, SPENT])
    cell = assign.cell("edits", STOPPED, plan.edits()[PREFIX])
    job = assign.issue(pins, cell, policy.CONTROLLER)
    claim = dict(
        cell=cell,
        job=digest(job),
        session=assign.actor(job).session,
        code=policy.CONTROLLER,
        previous=last,
        last_witness=parallel,
        spent=spent,
        reserve=witness.guard(spent),
        image=lock.IMAGE,
    )
    token = opening(ORIGINAL / str(STOPPED), COUNTERS / str(STOPPED), claim)
    path = RETIREMENT / "retired.json"
    if create:
        listing(RETIREMENT, [])
        save(path, common.attested("p24-retired", fixed()))
    listing(RETIREMENT, ["retired.json"])
    value = load(path, private=True)
    exact(common.attest("p24-retired", value), fixed())
    if not create:
        from . import amendment

        exact(digest(value), amendment.RETIRED)
    print("RETIRED", STOPPED, digest(value), flush=True)
    return token
