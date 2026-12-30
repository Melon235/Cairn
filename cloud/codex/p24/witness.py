"""Independent signatures over offline tool messages, including explicit no-write outcomes."""

import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from cloud.codex.p15b import isolate
from cloud.codex.p15b.common import PATH, receive, send
from cloud.codex.p21 import installer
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
from cloud.codex.p23 import common, counter

from . import plan

WITNESS = counter.WITNESS


def guard(spent):
    # Separate synthetic ledger. Carry the frozen historical exposure, never release a hold.
    exact(counter.guard("study", spent, 0), plan.RESERVE)
    return plan.RESERVE


def meter(arm, rows, *, closed=True):
    need(arm in ("N", "G"))
    # Keep all published request, context, output, tool, duplicate and reservation limits.
    result = counter.meter(arm, rows, closed=False)
    if closed:
        names = [e["tool"] for e in rows]
        if "write" in names:
            exact(result, counter.meter(arm, rows))
        else:
            need(all(r["phase"] == "locate" for r in rows))
            need(
                names
                in (
                    ["end"],
                    ["read", "read", "end"],
                    ["cairn_read", "read", "read", "read", "end"],
                ),
                "NO_WRITE",
            )
        need(len(rows) <= 10 and result["changes"] in (0, 2))
    return result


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
        data = common.attest("p24-counter", note)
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
            for p in (
                "ipc",
                "hub",
                "audit",
                "out",
                "vault",
                "inputs",
                "builders",
                "prior",
                "labels",
                "subjects",
                "edits",
                "grade",
            )
        )
    )
    claim = receive()
    cell = claim["cell"]
    n = cell["number"]
    need(type(n) is int and 1 <= n <= len(plan.edits()))
    exact(claim["reserve"], guard(claim["spent"]))
    directory(WITNESS)
    exact(
        sorted(p.name for p in WITNESS.iterdir()), [f"{i:02}" for i in range(1, n)], "ROLLBACK"
    )
    if n > 1:
        files = sorted((WITNESS / f"{n - 1:02}").iterdir())
        prior = load(files[-1], private=True)
        exact(link(prior), claim["last_witness"], "LAST_WITNESS")
        previous_close = common.attest("p24-counter", prior)["value"]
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
            public=public, payload=value, signature=common.signature(key, "p24-counter", value)
        )
        save(folder / f"{i:02}", note)
        previous = link(note)
        send(previous)

    append(0, claim)
    start = time.monotonic()
    rows = []
    while True:
        event = receive()
        need(time.monotonic() - start <= counter.plan.LIMITS["seconds"], "WALL")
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
        [*cmd[:-1], "cloud.codex.p24.witness"],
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
