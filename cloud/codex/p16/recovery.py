"""Single-writer, loopback-only P1.6 rehearsal. Recovery has no transport argument."""

import fcntl
import os
import socket
import time
from contextlib import contextmanager
from pathlib import Path

from cloud.codex.p15 import claim, gate, identity
from cloud.codex.p15b import audit, registry
from cloud.codex.p15b.common import ROOT, read, save
from evaluation.development.flash.construction.trial import ledger, tickets
from evaluation.development.flash.construction.trial.base import (
    changed,
    digest,
    encode,
    scope,
)
from evaluation.development.flash.construction.trial.ledger import require
from evaluation.development.flash.pilot.billing import store

from . import worker
from .events import Trace, TracedGate
from .history import History, contents, opened, proofs

DIRECTORIES = {"leases", "relay", "deliveries", "decisions"}


class Rehearsal:
    """The caller retains an independent witness directory and an ephemeral signing key."""

    def __init__(self, root, witness, key):
        require(
            all(
                p.is_absolute()
                and p == p.resolve()
                and not p.is_relative_to(ROOT)
                and not p.is_relative_to(identity.ROOT)
                for p in (root, witness)
            )
            and not root.is_relative_to(witness)
            and not witness.is_relative_to(root)
            and not identity.ROOT.exists()
            and {name for _, name in socket.if_nameindex()} == {"lo"}
            and not {"DEEPSEEK_API_KEY", "OPENAI_API_KEY", "HTTPS_PROXY", "CAIRN_DSN"}
            & os.environ.keys(),
            "Disconnected rehearsal only",
        )
        self.root = root
        self.witness = witness
        self.key = key
        self.public = key.public_key().public_bytes_raw().hex()
        require(
            self.public != registry.previous.read(registry.PUBLIC)["identity"]["public"],
            "Test signer required",
        )
        self.record = registry.create(self.public)
        sources = {
            p.name: registry.previous.checksum(p) for p in Path(__file__).parent.glob("*.py")
        }
        self.binding = digest(
            [
                "p16-loopback-v1",
                self.record,
                sources,
                str(root),
                str(witness),
                identity.boot().hex(),
            ]
        )

    def create(self):
        for directory in (self.root, self.witness):
            directory.mkdir(mode=0o700)
            identity.sync(directory.parent)
        for name in DIRECTORIES:
            (self.root / name).mkdir(mode=0o700)
        identity.exclusive(self.root / "events.jsonl", b"")
        save(self.witness / "start", claim.signed(dict(run=self.binding), self.key))

    @contextmanager
    def locked(self):
        identity.check(self.root, directory=True)
        fd = os.open(self.root, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)

    def trace(self, lease):
        return Trace(self.root / "events.jsonl", lease["position"], lease["attempt"])

    def capture(self, port, run):
        """Reserve once. run receives a scoped gate and returns the collected tree and meter."""
        with self.locked():
            history = self._restore(finish=False)
            book = ledger.Journal(self.root / "leases", "loopback")
            require(book.rows == history.rows and book.state == history.state, "Stale journal")
            position, attempt = history.state["done"] + 1, len(history.rows) + 1
            require(position <= len(ledger.SCHEDULE), "Completed")
            slot = ledger.SCHEDULE[position - 1]
            trace = Trace(self.root / "events.jsonl", position, attempt)
            number = str(attempt)
            start = time.monotonic_ns()
            with trace.at("reserve"):
                lease = read(book.reserve(registry.binding(self.record, slot)))
                history.check_lease(lease)
                save(
                    self.witness / number,
                    claim.signed(dict(run=self.binding, lease=digest(lease)), self.key),
                )
                relay = TracedGate(
                    self.root / "relay" / number,
                    self.key,
                    lease,
                    slot,
                    tickets.prompt(slot["feature"], slot["stage"]),
                    lease["contract"],
                    gate.Loopback(port),
                    trace=trace,
                )
            chain = history.chains[slot["feature"], slot["arm"]]
            with trace.at("session"):
                after, raw = run(relay, chain)
            n = len(relay.sent)
            with trace.at("reconcile", n):
                bill = relay.reconcile(raw)
                before = history.before(slot, raw)
                require(scope(before, after, slot["stage"]), "Changed a protected path")
                patch = {k: after[k].decode() for k in changed(before, after)}
                if bill["lost"]:
                    require(not patch, "Patch on loss")
                    patch = None
                require("wall_ms" not in raw and "patch" not in raw, "Premature settlement")
            with trace.at("checkpoint", n):
                wire = proofs(relay.folder)
                data = dict(raw=raw, patch=patch, start=start)
                signature = claim.signed(self._statement(lease, wire, data), self.key)
                save(self.root / "deliveries" / number, dict(data=data, signature=signature))

    def _statement(self, lease, wire, data):
        return dict(
            run=self.binding, lease=digest(lease), proofs=digest(wire), delivery=digest(data)
        )

    def recover(self):
        """Rebuild all chains and finish a signed local delivery without a new reservation."""
        with self.locked():
            return self._restore(finish=True)

    def _restore(self, *, finish):
        with Trace(self.root / "events.jsonl").at("restore"):
            require(contents(self.root) == DIRECTORIES | {"events.jsonl"}, "Unexpected files")
            claim.verify(read(self.witness / "start"), self.public, dict(run=self.binding))
            leases = contents(self.root / "leases")
            count = sum(name.endswith(".json") for name in leases)
            staged = f"{count:03d}.new"
            closing = staged in leases
            numbers = {str(i) for i in range(1, count + 1)}
            require(
                count <= ledger.STARTS
                and leases
                == {f"{i:03d}.json" for i in range(1, count + 1)}
                | ({staged} if closing else set())
                and contents(self.witness) == numbers | {"start"}
                and contents(self.root / "relay") == numbers,
                "Wrong high-water mark",
            )
            require(contents(self.root / "deliveries") == numbers, "No signed delivery")
            decisions = contents(self.root / "decisions")
            require(decisions in (numbers, numbers - {str(count)}), "Decision gap")
            require(not closing or (finish and str(count) in decisions), "Unproven draft")
            history = History(self.record, "loopback")
            for i in range(1, count + 1):
                path = self.root / "leases" / f"{i:03d}.json"
                row = read(path)
                if closing and i == count:
                    require(row["open"] is True, "Draft for closed lease")
                lease = opened(row)
                slot = history.check_lease(lease)
                require(
                    row["open"] is False
                    or (finish and i == count and encode(lease) == encode(row)),
                    "Outstanding lease",
                )
                number = str(i)
                claim.verify(
                    read(self.witness / number),
                    self.public,
                    dict(run=self.binding, lease=digest(lease)),
                )
                self._replay(history, slot, lease, path, row, number in decisions)
            return history

    def _replay(self, history, slot, lease, path, stored, decided):
        number = str(lease["attempt"])
        trace = self.trace(lease)
        with trace.at("checkpoint", replay=decided):
            wire = proofs(self.root / "relay" / number)
            checkpoint = read(self.root / "deliveries" / number)
            data = checkpoint["data"]
            claim.verify(
                checkpoint["signature"], self.public, self._statement(lease, wire, data)
            )
            raw, patch = data["raw"], data["patch"]
            before = history.before(slot, raw)
            bill = ledger.inspect(raw, slot["arm"], lease["previous_nusd"])
            audit.verify_wire(self.public, dict(receipt=dict(lease, raw=raw), proofs=wire))
            if bill["lost"]:
                require(patch is None, "Patch on loss")
            else:
                raw = dict(raw, patch=digest(patch))
            n = bill["requests"]
            decision = self.root / "decisions" / number
            if decided:
                receipt = read(decision)
                grade, wall_ms = receipt["grade"], receipt["wall_ms"]
            else:
                require(stored["open"] is True, "Missing decision")
        if not decided:
            with trace.at("grade", n):
                grade = None if bill["lost"] else worker.grade(slot, before, patch, raw, trace)
                wall_ms = (time.monotonic_ns() - data["start"]) // 1_000_000
        with trace.at("commit", n, replay=decided):
            row = dict(
                lease,
                open=False,
                held=bill["cost_nusd"],
                bill=bill,
                raw=dict(raw, wall_ms=wall_ms),
                grade=grade,
            )
            statement = dict(run=self.binding, checkpoint=digest(checkpoint), row=digest(row))
            if decided:
                claim.verify(receipt["signature"], self.public, statement)
            if not stored["open"]:
                require(encode(stored) == encode(row), "Changed settlement")
            history.append(row, patch)
            if not decided:
                save(
                    decision,
                    dict(
                        grade=grade,
                        wall_ms=wall_ms,
                        signature=claim.signed(statement, self.key),
                    ),
                )
        if stored["open"]:
            with trace.at("close", n):
                require(encode(read(path)) == encode(lease), "Lease replaced")
                # billing.store fsyncs a .new file before os.replace. After a crash
                # only promote the exact row covered by the durable signed decision.
                draft = path.with_suffix(".new")
                if draft.exists():
                    require(encode(read(draft)) == encode(row), "Conflicting draft")
                    with draft.open("rb") as source:
                        os.fsync(source.fileno())
                    os.replace(draft, path)
                    identity.sync(path.parent)
                else:
                    store(path, row)
                require(encode(read(path)) == encode(row), "Failed to close")
