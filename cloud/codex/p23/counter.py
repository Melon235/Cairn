"""A separate append-only participant counter, scoped to the disconnected rehearsal.

It never mounts a delivery, judge, authority or database directory. Independent
physical storage and an external signer remain requirements for a paid run.
"""

import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from cloud.codex.p15b import isolate
from cloud.codex.p15b.common import PATH, receive, send
from cloud.codex.p20.p21 import costs
from cloud.codex.p21 import calibration, installer
from cloud.codex.p21.core import (
    HASH,
    digest,
    directory,
    disconnected,
    exact,
    load,
    need,
    save,
    sync,
)

from . import common, plan

WITNESS = Path("/witness")


def guard(batch, spent, earlier):
    need(costs.valid(earlier) and costs.valid(spent), "UNKNOWN")
    if batch == "study":
        need(earlier <= calibration.SUBLIMIT, "PRIOR_COST")
        need(costs.fits(costs.PEAK_OBSERVED, spent + earlier, 0, costs.LIMIT), "CEILING")
    else:
        need(batch in ("demo", "four", "practice") and earlier == 0)
        need(
            calibration.example_coverage(
                history=costs.PEAK_OBSERVED,
                other=0,
                settled=spent,
                open_calibration=0,
                ceiling=costs.LIMIT,
                subcap=calibration.SUBLIMIT,
            ),
            "SUBLIMIT",
        )
    return costs.RESERVE


def allowed(arm, phase):
    need(arm in list(plan.ARMS))
    if phase == "locate":
        return ["cairn_read", "read"] if arm in "GB" else ["read"]
    need(phase in ("first", "revise") and (phase != "revise" or arm in "VB"), "PHASE")
    return ["read", "write"]


def meter(arm, rows, *, closed=True):
    need(0 < len(rows) <= plan.LIMITS["requests"], "COUNT")
    inbound = outbound = edits = 0
    found = set()
    labels = []
    index = 0
    for e in rows:
        exact(
            sorted(e), sorted("phase index request bytes reply out tool tools visible".split())
        )
        phase = e["phase"]
        if not labels or phase != labels[-1][0]:
            need(not labels or labels[-1][-1] == "end", "UNFINISHED")
            labels.append([phase])
            index = 0
        index += 1
        exact(e["index"], index)
        need("end" not in labels[-1][1:] and index <= 6)
        exact(e["tools"], allowed(arm, phase), "TOOLS")
        need(e["tool"] in [*e["tools"], "end"])
        need(type(e["visible"]) is bool and (not e["visible"] or "cairn_read" in e["tools"]))
        labels[-1].append(e["tool"])
        need(all(HASH.fullmatch(e[k]) for k in ("request", "reply")))
        need(e["request"] not in found, "DUPLICATE_REQUEST")
        found.add(e["request"])
        for v, limit in (("bytes", "request_bytes"), ("out", "reply")):
            need(type(e[v]) is int and 0 < e[v] <= plan.LIMITS[limit], "OVERSIZE")
        inbound += e["bytes"]
        outbound += e["out"]
        edits += int(e["tool"] == "write")
        need(outbound <= plan.LIMITS["output"] and edits <= plan.LIMITS["changes"], "QUOTA")
    phases = [k for k, *_ in labels]
    exact(phases, ["locate", "first", "revise"][: len(phases)])
    if closed:
        need(len(labels) in (2, 3))
        lead = ["cairn_read", "read"] if rows[0]["tool"] == "cairn_read" else []
        exact(labels[0], ["locate", *lead, "read", "read", "end"])
        for label in labels[1:]:
            exact(label[1:], ["read", "read", "write", "write", "end"])
    shadow = costs.total((inbound, 0, outbound))
    need(shadow <= costs.RESERVE, "RESERVATION")
    return dict(
        messages=len(rows),
        input_bytes=inbound,
        reply_bytes=outbound,
        changes=edits,
        shadow_nusd=shadow,
        actual_nusd=0,
        provider_requests=0,
    )


def link(row):
    return digest(row)


def verify_record(folder, claim, events, final):
    directory(folder)
    exact(
        sorted(f.name for f in folder.iterdir()),
        [f"{i:02}" for i in range(len(events) + 2)],
        "GAP",
    )
    previous = digest(claim)
    public = None
    for index, value in enumerate([claim, *events, final]):
        note = load(folder / f"{index:02}", private=True)
        data = common.attest("witness", note)
        if index == 0:
            public = note["public"]
        exact(note["public"], public)
        exact(data, dict(index=index, previous=previous, value=value), "WITNESS")
        previous = link(note)
    return previous


def main():
    disconnected()
    need(
        not any(
            Path("/" + p).exists()
            for p in ("ipc", "hub", "audit", "out", "vault", "inputs", "builders")
        )
    )
    claim = receive()
    cell = claim["cell"]
    n = cell["number"]
    need(type(n) is int and 1 <= n <= 64)
    exact(claim["reserve"], guard(cell["batch"], claim["spent"], claim["earlier"]))
    directory(WITNESS)
    exact(
        sorted(p.name for p in WITNESS.iterdir()), [f"{i:02}" for i in range(1, n)], "ROLLBACK"
    )
    if n > 1:
        files = sorted((WITNESS / f"{n - 1:02}").iterdir())
        prior = load(files[-1], private=True)
        exact(link(prior), claim["last_witness"], "LAST_WITNESS")
        previous_close = common.attest("witness", prior)["value"]
        exact(previous_close["cumulative"], claim["spent"], "PRIOR_METER")
    else:
        exact([claim["last_witness"], claim["spent"]], ["0" * 64, 0])
    folder = WITNESS / f"{n:02}"
    folder.mkdir(mode=0o700)
    sync(WITNESS)
    key, public = common.keypair()
    previous = digest(claim)

    def append(i, entry):
        nonlocal previous
        value = dict(index=i, previous=previous, value=entry)
        note = dict(
            public=public, payload=value, signature=common.signature(key, "witness", value)
        )
        save(folder / f"{i:02}", note)
        previous = link(note)
        send(previous)

    append(0, claim)
    start = time.monotonic()
    rows = []
    while True:
        event = receive()
        need(time.monotonic() - start <= plan.LIMITS["seconds"], "WALL")
        if "close" in event:
            final = event["close"]
            metrics = meter(cell["arm"], rows)
            exact(final["usage"], metrics)
            exact(final["events"], digest(rows))
            exact(final["cumulative"], claim["spent"] + metrics["shadow_nusd"])
            append(len(rows) + 1, final)
            break
        rows.append(event)
        meter(cell["arm"], rows, closed=False)
        append(len(rows), event)


@contextmanager
def live(claim):
    cmd = isolate.sandbox("worker")
    i = cmd.index("--remount-ro")
    cmd[i:i] = ["--bind", str(WITNESS), str(WITNESS)]
    with subprocess.Popen(
        [*cmd[:-1], "cloud.codex.p23.counter"],
        env={"PATH": PATH},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
    ) as child:
        try:

            def report(value):
                send(value, child.stdin)
                seal = installer.line(child, 50)
                need(isinstance(seal, str) and HASH.fullmatch(seal))
                return seal

            first = report(claim)
            yield first, report
            child.stdin.close()
            need(child.wait(30) == 0 and not child.stdout.read(1))
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(30)


if __name__ == "__main__":
    os.umask(0o077)
    common.run(main)
