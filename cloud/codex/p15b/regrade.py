"""Private JSON stream to a second disconnected process with the frozen judge."""

import os
from contextlib import contextmanager

from evaluation.development.flash.construction.trial import recount
from evaluation.development.flash.construction.trial.ledger import require

from .common import receive, send
from .isolate import child, sandbox


@contextmanager
def isolated():
    with child(sandbox("regrade")) as p:

        def compare(slot, before, after, raw, grade):
            send(
                dict(
                    slot=slot,
                    before={k: v.decode() for k, v in before.items()},
                    after={k: v.decode() for k, v in after.items()},
                    raw=raw,
                    grade=grade,
                ),
                p.stdin,
            )
            require(receive(p.stdout) == "MATCH", "Regrade failed")

        yield compare
        send("finish", p.stdin)
        require(receive(p.stdout) == "CLOSED", "Regrade did not close")


if __name__ == "__main__":
    os.umask(0o077)
    while True:
        entry = receive()
        if entry == "finish":
            send("CLOSED")
            break
        before, after = (
            {k: v.encode() for k, v in entry[name].items()} for name in ("before", "after")
        )
        recount.regrade(entry["slot"], before, after, entry["raw"], entry["grade"])
        send("MATCH")
