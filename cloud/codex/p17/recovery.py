"""Opt-in, single-boot fenced replay. No recovery path can obtain a transport."""

import os
import threading
from contextlib import contextmanager

from cloud.codex.p15 import gate
from cloud.codex.p15b import registry
from cloud.codex.p15b.common import ROOT, read
from cloud.codex.p16.events import Trace
from cloud.codex.p16.history import contents, opened, proofs
from cloud.codex.p16.recovery import Rehearsal
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import digest, encode, sha
from evaluation.development.flash.construction.trial.ledger import require


def sources():
    return {
        str(p.relative_to(ROOT)): sha(p.read_bytes())
        for pattern in (
            "src/cairn/**/*.py",
            "cloud/codex/p17/*.py",
            "cloud/codex/p17/*.sh",
            "tests/integration/p1[67]_*.py",
        )
        for p in sorted(ROOT.glob(pattern))
    }


class _Sender:
    """Authorize one byte-identical loopback send under the current generation."""

    def __init__(self, trial, relay):
        self.trial = trial
        self.relay = relay
        self.owner = trial.owner
        self.serial = threading.Lock()

    def __getattr__(self, name):
        return getattr(self.relay, name)

    @property
    def closed(self):
        return self.relay.closed

    @closed.setter
    def closed(self, value):
        self.relay.closed = value

    def exchange(self, n, grant, raw):
        if not self.serial.acquire(blocking=False):
            self.closed = True
            raise PermissionError("Concurrent send")
        try:
            trial = self.trial
            require(
                self.owner == (os.getpid(), trial.state["generation"]) == trial.owner
                and type(self.transport) is gate.Loopback
                and not self.closed
                and digest(self.grant) == grant,
                "Stale sender",
            )
            require(
                ledger.integer(n, 1)
                and n == len(self.sent) + 1
                and n <= 24
                and self.output + 2048 <= 24576,
                "Quota",
            )
            trial.check_lease(self.lease)
            trial.append(
                "dispatch",
                lease=digest(self.lease),
                grant=grant,
                ticket=self.grant,
                n=n,
                body=sha(raw),
                ceiling=self.lease["previous_nusd"] + self.spent + ledger.CAP,
            )
            # Original gate still enforces model, budget, quota and full message policy.
            try:
                reply = self.relay.exchange(n, grant, raw)
            except gate.NoResponse:
                trial.append("receipt", proof=read(self.folder / f"{n}.lost"))
                raise
            trial.append("receipt", proof=read(self.folder / f"{n}.settled"))
            return reply
        except BaseException:
            self.closed = True
            raise
        finally:
            self.serial.release()


class _Decision(Trace):
    def __init__(self, trial, lease):
        super().__init__(trial.root / "events.jsonl", lease["position"], lease["attempt"])
        self.trial = trial

    @contextmanager
    def at(self, stage, request=None, *, replay=False):
        with super().at(stage, request, replay=replay):
            yield
            # P1.6 verifies an existing decision before this point, or creates it once.
            pending = self.trial.state["pending"]
            if stage == "commit" and pending and pending["attempt"] == self.attempt:
                result = digest(read(self.trial.root / "decisions" / str(self.attempt)))
                if pending["decision"] is None:
                    self.trial.append("decision", record=result)
                else:
                    require(pending["decision"] == result, "Changed decision")


class Fenced(Rehearsal):
    """One handle attaches to a specific witness tip. Only the first claimant can use it."""

    def __init__(self, root, witness, key, authority):
        super().__init__(root, witness, key)
        self.binding = digest(["p17-loopback-v1", self.binding, authority.public, sources()])
        self.authority = authority
        self.head = authority.current()
        self.owner = None

    @property
    def state(self):
        return self.head["payload"]["state"]

    def append(self, action, **fields):
        self.head = self.authority.append(self.head, action, **fields)

    def create(self):
        with self.authority.exclusive():
            require(self.head is None and self.authority.current() is None, "Already started")
            super().create()
            self.append("start", run=self.binding, issuer=self.public)

    @contextmanager
    def locked(self):
        with super().locked(), self.authority.exclusive():
            require(self.head and self.state["run"] == self.binding, "Wrong run")
            self.append("claim")
            self.owner = (os.getpid(), self.state["generation"])
            try:
                yield
            finally:
                self.owner = None

    def trace(self, lease):
        return _Decision(self, lease)

    def capture(self, port, run):
        return super().capture(port, lambda relay, chain: run(_Sender(self, relay), chain))

    def check_lease(self, lease):
        pending = self.state["pending"]
        state = self.state["ledger"]
        require(
            pending
            and all(pending[k] == lease[k] for k in ("attempt", "position", "slot", "contract"))
            and lease["transport"] == "loopback"
            and lease["open"] is True
            and lease["previous_nusd"] == state["spent"]
            and lease["prior"] == state["chain"],
            "Stale lease",
        )

    def _preflight(self, finish):
        closed, pending = self.state["closed"], self.state["pending"]
        leases = self.root / "leases"
        require(
            sum(p.endswith(".json") for p in contents(leases))
            == closed + int(pending is not None),
            "Rolled-back work",
        )
        if closed:
            prior = read(leases / f"{closed:03d}.json")
            require(
                not prior["open"] and digest(prior) == self.state["ledger"]["chain"],
                "Different settlement",
            )
        if not pending:
            return
        number = str(pending["attempt"])
        require(number in contents(self.root / "deliveries"), "No signed delivery")
        require(finish, "Outstanding lease")
        lease = opened(read(leases / f"{pending['attempt']:03d}.json"))
        self.check_lease(lease)
        require(pending["lease"] == digest(lease), "Wrong reservation")
        wire = proofs(self.root / "relay" / number)
        holds = [wire[f"{n}.hold"]["payload"] for n in range(1, len(pending["requests"]) + 1)]
        require(
            [[h["body"], h["ceiling"]] for h in holds] == pending["requests"]
            and len(holds) == sum(k.endswith(".hold") for k in wire),
            "Missing or changed authorization",
        )
        receipts = []
        for n in range(1, len(holds) + 1):
            step = "lost" if pending["lost"] and n == len(holds) else "settled"
            receipts.append(digest(wire[f"{n}.{step}"]))
        require(
            pending["grant"] == digest(wire["grant"]) and receipts == pending["receipts"],
            "Changed receipts",
        )
        if pending["decision"]:
            require(
                number in contents(self.root / "decisions")
                and digest(read(self.root / "decisions" / number)) == pending["decision"],
                "Missing or changed decision",
            )

    def _restore(self, *, finish):
        self._preflight(finish)
        history = super()._restore(finish=finish)
        if self.state["pending"]:
            row = history.rows[-1]
            decision = read(self.root / "decisions" / str(row["attempt"]))
            self.append(
                "close",
                chain=digest(row),
                decision=digest(decision),
                cost=row["bill"]["cost_nusd"],
                lost=row["bill"]["lost"],
            )
        require(encode(history.state) == encode(self.state["ledger"]), "Reconciliation failed")
        if not finish:
            position = history.state["done"]
            require(position < len(ledger.SCHEDULE), "Completed")
            self.append(
                "begin", contract=registry.binding(self.record, ledger.SCHEDULE[position])
            )
        return history
