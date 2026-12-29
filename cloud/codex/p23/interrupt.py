"""Cut the actual offline counter at several durable boundaries, without a client."""

import sys
from pathlib import Path

from cloud.codex.p21.core import (
    HASH,
    ZERO,
    Stop,
    digest,
    directory,
    disconnected,
    exact,
    load,
    need,
    save,
)

from . import common, counter, plan

STAGES = {
    "claimed": 0,
    "response": 1,
    "delivered": 8,
    "signed": 9,
    "duplicate": 1,
    "tamper": 8,
    "control": 9,
}


class Interruption(Exception):
    pass


def setup(name):
    need(name in STAGES)
    cell = plan.schedule("practice")[0]
    exact(cell["arm"], "N")
    claim = dict(
        cell=cell,
        last_witness=ZERO,
        spent=0,
        earlier=0,
        reserve=counter.guard("practice", 0, 0),
        policy=plan.DOMAIN,
        fixture=digest(["no client", name]),
    )
    events = []
    for phase, tools in (
        ("locate", ["read", "read", "end"]),
        ("first", ["read", "read", "write", "write", "end"]),
    ):
        for i, action in enumerate(tools, 1):
            events.append(
                dict(
                    phase=phase,
                    tools=counter.allowed("N", phase),
                    index=i,
                    tool=action,
                    bytes=300,
                    out=120,
                    visible=False,
                    request=digest([name, i, phase]),
                    reply=digest([action, i]),
                )
            )
    usage = counter.meter("N", events)
    close = dict(
        usage=usage,
        events=digest(events),
        body=digest([claim, events]),
        cumulative=usage["shadow_nusd"],
    )
    return claim, events, close


def stamp(directory_, name):
    claim, events, close = setup(name)
    result = [claim, *events, close][: STAGES[name] + 1]
    directory(directory_)
    exact(sorted(p.name for p in directory_.iterdir()), ["01"])
    chain = directory_ / "01"
    directory(chain)
    exact(sorted(p.name for p in chain.iterdir()), [f"{i:02}" for i in range(len(result))])
    public = None
    previous = digest(claim)
    for i, value in enumerate(result):
        note = load(chain / f"{i:02}", private=True)
        exact(common.attest("witness", note), dict(index=i, previous=previous, value=value))
        if i == 0:
            public = note["public"]
        exact(note["public"], public)
        previous = digest(note)
    if STAGES[name] == 9:
        exact(counter.verify_record(chain, claim, events, close), previous)
    else:
        try:
            counter.verify_record(chain, claim, events, close)
        except Stop as exc:
            exact(str(exc), "GAP")
        else:
            need(False, "FALSE_CLOSE")
    return dict(case=name, tip=previous, frames=len(result), counter_closed=STAGES[name] == 9)


def exercise(name):
    directory(counter.WITNESS)
    need(not list(counter.WITNESS.iterdir()), "SPENT")
    claim, events, close = setup(name)
    rejected = None
    try:
        with counter.live(claim) as (_, report):
            if name == "claimed":
                raise Interruption
            for n, event in enumerate(events, 1):
                report(event)
                if n == 1:
                    if name == "response":
                        raise Interruption
                    if name == "duplicate":
                        rejected = "duplicate"
                        report(event)
                        need(False, "DUPLICATE")
            if name == "delivered":
                raise Interruption
            if name == "tamper":
                rejected = "tamper"
                report(dict(close=dict(close, cumulative=close["cumulative"] - 1)))
                need(False, "UNDERCOUNT")
            report(dict(close=close))
            if name == "signed":
                raise Interruption
    except Interruption:
        need(name in ("claimed", "response", "delivered", "signed"))
    except ValueError as exc:
        need(name == rejected and str(exc) == "IPC closed", "UNEXPECTED_CHILD")
    else:
        exact(name, "control")
    receipt = stamp(counter.WITNESS, name)
    # Fork a fresh counter with the old controller view. It must refuse before
    # the caller can send even its first message. The on-disk prefix cannot move.
    try:
        with counter.live(claim):
            need(False, "DOUBLE_OPEN")
    except ValueError as exc:
        exact(str(exc), "IPC closed")
    else:
        need(False, "REPLAY")
    exact(receipt, stamp(counter.WITNESS, name))
    result = common.attested("counter-interruption", dict(**receipt, reopen=False, provider=0))
    save(common.OUT / name, result)
    print("REFUSED", name, receipt["frames"], flush=True)


def check(notes):
    exact(sorted(notes), sorted(STAGES))
    tips = set()
    for k, value in notes.items():
        data = common.attest("counter-interruption", value)
        need(HASH.fullmatch(data["tip"]) and data["tip"] not in tips)
        tips.add(data["tip"])
        exact(
            data,
            dict(
                case=k,
                tip=data["tip"],
                frames=STAGES[k] + 1,
                counter_closed=STAGES[k] == 9,
                reopen=False,
                provider=0,
            ),
        )
    return dict(refused=len(tips), frames=sum(STAGES.values()) + len(tips), provider=0)


def audit(base):
    logs = base / "logs"
    directory(logs)
    notes = {k: load(logs / k, private=True) for k in STAGES}
    exact(len(list(logs.iterdir())), len(notes))
    check(notes)
    for k in STAGES:
        expected = stamp(base / k, k)
        exact(notes[k]["payload"], dict(**expected, reopen=False, provider=0))
    return notes


if __name__ == "__main__":

    def main():
        disconnected()
        need(
            not any(
                Path("/" + k).exists()
                for k in ("vault", "hub", "book", "ipc", "builders", "audit")
            )
        )
        (name,) = sys.argv[1:]
        if name == "audit":
            notes = audit(Path("/readback"))
            exact(notes, load(common.HERE / "interruptions.json"))
            print("COUNTER_CHECKED", digest(notes), flush=True)
        else:
            exercise(name)

    common.run(main)
