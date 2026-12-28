"""Detachable process for the synthetic guest tests only.

The worker has no execution disk, no writable mount outside its private tmpfs
and no signing interface for arbitrary events. It derives every transition
from its own copy of the prescribed scenario. Loss is fatal, including after
an unacknowledged write. This is not a persistent key service.
"""

import os
import re
import sys
from dataclasses import asdict
from pathlib import Path

from cloud.codex.p15b.common import receive, send
from cloud.codex.p20.recovery import audit, guardian, state
from evaluation.development.flash.construction.trial.base import digest as identifier

from . import transfer
from .core import digest, disconnected, exact, need

ERRORS = (
    "Signer tip changed",
    "Already finished",
    "Conflicting decision",
    "No pending attempt",
    "No signed delivery",
    "Dispatch rejected",
    "No new position",
)


def item(slot, cursor):
    charge, ceiling = cursor.budget
    return dict(
        slot=slot,
        length=cursor.index,
        tip=cursor.tip,
        blocked=cursor.frozen,
        sent=cursor.state["sent"],
        closed=cursor.state["closed"],
        charged=charge,
        ceiling=ceiling,
    )


class Desk:
    def __init__(self, root, mode, source):
        self.provider = guardian.Vault(root / "anchor")
        self.source = transfer.valid_sha(source)
        self.mode = mode
        self.journals = {}
        self.intake = {}
        for slot in audit.SLOTS[mode]:
            log = guardian.Journal(root, slot, None, self.provider, lambda: self.source)
            self.journals[log.run] = log
            self.intake[slot] = []
        self.current = {run: state.Cursor() for run in self.journals}
        self.pending = None
        self.proposed = None

    def expect(self):
        need(self.pending is None and self.proposed is None, "UNCERTAIN")

    def event(self, run, previous, op):
        self.expect()
        prior = self.current[run]
        exact(previous, digest(asdict(prior)), "STALE_CURSOR")
        if prior.index:
            self.provider.confirm(run, prior.tip)
        values = self.provider.event(prior, op, run)
        sequence = audit.sequence(self.mode, self.journals[run].slot)
        exact(sequence[prior.index : prior.index + 1], [op], "SCENARIO")
        self.pending = (run, op, *values)
        return values

    def frame(self, details):
        need(self.pending and self.proposed is None, "MISSING_INTENT")
        run, op, event, signed = self.pending
        prior = self.current[run]
        actor, grant = details["actor"], details["transfer"]
        if op == "claim":
            transfer.valid_sha(actor)
        else:
            exact([actor, grant], [prior.actor, None])
        exact(
            details,
            dict(
                run=run,
                previous=prior.tip,
                index=prior.index + 1,
                source=self.source,
                op=op,
                actor=actor,
                event=event,
                record=signed,
                transfer=grant,
            ),
            "FRAME",
        )
        envelope = self.provider.issue("frame", **details)
        self.proposed = self.journals[run].apply(prior, envelope)
        return envelope

    def note(self, run, old, new):
        need(self.proposed is not None and self.pending, "UNPREPARED")
        ident, op, event, _ = self.pending
        exact([run, old, new], [ident, self.current[ident].tip, self.proposed.tip], "COMMIT")
        self.provider.note(run, old, new)
        self.current[run] = self.proposed
        if op == "dispatch":
            self.intake[self.journals[run].slot].append(event["body"])
        self.pending = self.proposed = None

    def handoff(self, fields):
        self.expect()
        run = fields["run"]
        actor = transfer.valid_sha(fields["actor"])
        prior = self.current[run]
        self.provider.confirm(run, prior.tip)
        nonce = fields["challenge"]
        need(re.fullmatch("[0-9a-f]{32}", nonce) and actor != prior.actor)
        exact(
            fields,
            dict(run=run, previous=prior.tip, source=self.source, actor=actor, challenge=nonce),
        )
        return self.provider.issue("transfer", **fields)

    def report(self, data):
        self.expect()
        expected = []
        for run, journal in self.journals.items():
            cursor = self.current[run]
            self.provider.confirm(run, cursor.tip)
            exact(cursor.index, len(audit.sequence(self.mode, journal.slot)))
            expected.append(item(journal.slot, cursor))
        arrivals = audit.order(self.mode, self.intake)
        exact(len(set(arrivals)), audit.COUNTS[self.mode])
        exact(len(arrivals), audit.COUNTS[self.mode])
        exact(
            data,
            dict(
                source=self.source,
                mode=self.mode,
                items=expected,
                issuer=self.provider.issuer,
                arrivals=identifier(arrivals),
            ),
        )
        return self.provider.issue("observer", **data)

    def handle(self, op, params):
        if op == "confirm":
            self.expect()
            return self.provider.confirm(*params)
        if op == "event":
            return self.event(*params)
        if op == "note":
            return self.note(*params)
        if op == "frame":
            return self.frame(params)
        if op == "transfer":
            return self.handoff(params)
        need(op == "observer", "BAD_SCOPE")
        return self.report(params)


def main(mode):
    disconnected()
    need(
        not any(
            Path(s).exists()
            for s in ("/out", "/workspace/cairn-progress", "/workspace/.cairn-p1/home/.cache")
        )
    )
    worker = Desk(Path("/tmp"), mode, digest(transfer.contract()))
    send([worker.provider.issuer, worker.provider.signer])
    count = 0
    while True:
        count += 1
        serial, name, params = receive()
        exact(serial, count, "REORDER")
        if name == "stop":
            worker.expect()
            exact(params, [])
            send([count, "CLOSED"])
            return
        try:
            data = worker.handle(name, params)
        except ValueError as exc:
            # A fixed vocabulary allows exercising the old negative controls.
            reason = next((s for s in ERRORS if s in str(exc)), None)
            if reason is None:
                raise
            send([count, "REFUSED", reason])
        else:
            send([count, "ACCEPTED", data])


class Remote:
    def __init__(self, channel):
        self.channel = channel
        self.issuer, self.signer = channel.read()
        transfer.valid_sha(self.issuer)
        transfer.valid_sha(self.signer)
        need(self.issuer != self.signer)
        self.serial = 0
        self.available = True

    def exchange(self, op, data):
        need(self.available)
        self.serial += 1
        self.channel.send([self.serial, op, data])
        count, outcome, response = self.channel.read()
        exact(count, self.serial)
        if outcome == "REFUSED":
            need(response in ERRORS)
            raise ValueError(response)
        exact(outcome, "ACCEPTED")
        return response

    def close(self):
        self.available = False
        self.channel.send([self.serial + 1, "stop", []])
        exact(self.channel.read(), [self.serial + 1, "CLOSED"])
        self.channel.end()

    def event(self, cursor, op, run):
        return self.exchange("event", [run, digest(asdict(cursor)), op])

    def issue(self, scope, **fields):
        need(scope in {"transfer", "frame", "observer"})
        return self.exchange(scope, fields)

    def note(self, run, old, new):
        exact(self.exchange("note", [run, old, new]), None)

    def confirm(self, run, tip):
        exact(self.exchange("confirm", [run, tip]), None)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        (mode,) = sys.argv[1:]
        main(mode)
    except Exception as exc:
        from .installer import stopped

        stopped(exc)
        raise SystemExit(1) from None
