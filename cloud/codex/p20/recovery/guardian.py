"""Ephemeral test identities and a read-back verifier for the local lab only."""

import fcntl
import json
import os
import re
import secrets
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloud.codex.p15 import claim
from cloud.codex.p18.journal import checked
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import digest, encode
from evaluation.development.flash.construction.trial.ledger import require

from .state import DOMAIN, Cursor, event_for, move, public
from .virtual import ZERO


def immutable(path, raw):
    require(path.resolve() == path, "Linked record")
    with path.open("xb") as file:
        os.fchmod(file.fileno(), 0o400)
        file.write(raw)
        file.flush()
        os.fsync(file.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read(path):
    info = path.lstat()
    require(
        path.resolve() == path
        and path.is_file()
        and info.st_nlink == 1
        and info.st_uid == os.getuid()
        and info.st_mode & 0o777 == 0o400
        and info.st_size <= 524288,
        "Untrusted journal record",
    )
    return path.read_bytes()


@contextmanager
def hold(root):
    descriptor = os.open(root, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


class Vault:
    """Test keys live outside all VMs. Loss of either key stops the run permanently."""

    def __init__(self, storage: Path):
        self._issuer = Ed25519PrivateKey.generate()
        self._signer = Ed25519PrivateKey.generate()
        self.issuer = public(self._issuer)
        self.signer = public(self._signer)
        self.available = True
        self.storage = storage
        storage.mkdir(mode=0o700)
        self.latest = {}

    def note(self, run, old, new):
        require(self.available and self.latest.get(run, ZERO) == old, "Signer rollback")
        dest = self.storage / run
        if old == ZERO:
            dest.mkdir(mode=0o700)
        immutable(dest / new.partition(".")[0], new.encode())
        self.latest[run] = new
        self.confirm(run, new)

    def confirm(self, run, tip):
        path = self.storage / run
        require(self.available and self.latest.get(run) == tip, "Signer tip changed")
        n = tip.partition(".")[0]
        require(
            path.resolve() == path
            and len(list(path.iterdir())) == int(n)
            and read(path / n) == tip.encode(),
            "Signer checkpoint lost",
        )

    def issue(self, scope, **fields):
        require(self.available, "No signer")
        require(scope in {"transfer", "frame", "snapshot", "observer"}, "Test scope only")
        return claim.signed(dict(domain=DOMAIN, purpose=scope, **fields), self._signer)

    def event(self, cursor, op, run):
        require(self.available, "No signer")
        event = event_for(cursor, op, self._issuer, run)
        record = (
            None if op == "deliver" else claim.signed(checked(cursor.head, event), self._signer)
        )
        return event, record


class Journal:
    """The raw witness disk is the compare-and-set point outside both execution VMs."""

    def __init__(self, root, slot, witness, vault, identity):
        require(type(slot) is int and 1 <= slot <= 128, "Wrong slot")
        self.root = root / f"slot-{slot:03}"
        self.slot = slot
        self.witness = witness
        self.vault = vault
        self.identity = identity
        self.keys = (vault.issuer, vault.signer)
        self.copies = (self.root / "primary", self.root / "replica")
        self.run = digest([DOMAIN, self.keys, slot])
        self.initial = identity()

    def create(self):
        self.root.mkdir(mode=0o700)
        for path in self.copies:
            path.mkdir(mode=0o700)
        with hold(self.root):
            require(self.witness.witness(self.slot) == Cursor().tip, "Existing run")
            return self.append(Cursor(), "start", "")

    def assert_build(self):
        require(
            self.keys == (self.vault.issuer, self.vault.signer)
            and self.vault.available
            and self.initial == self.identity(),
            "Issuer or source drift",
        )

    def transfer(self, prior, key, grant):
        require(grant is not None, "Missing transfer proof")
        expected = dict(
            domain=DOMAIN,
            purpose="transfer",
            actor=key,
            run=self.run,
            source=self.initial,
            previous=prior.tip,
            challenge=grant["payload"]["challenge"],
        )
        require(
            re.fullmatch("[a-f0-9]{32}", expected["challenge"]), "Invalid transfer challenge"
        )
        claim.verify(grant, self.keys[1], expected)

    def apply(self, prior, envelope):
        info = envelope["payload"]
        actor, op, event, record = (info[k] for k in ("actor", "op", "event", "record"))
        grant = info["transfer"]
        expected = dict(
            domain=DOMAIN,
            purpose="frame",
            transfer=grant,
            run=self.run,
            index=prior.index + 1,
            previous=prior.tip,
            source=self.initial,
            op=op,
            actor=actor,
            event=event,
            record=record,
        )
        claim.verify(envelope, self.keys[1], expected)
        if op == "claim":
            self.transfer(prior, actor, grant)
        else:
            require(grant is None, "Extraneous proof")
        state = move(prior, op, event, actor, record, self.keys[1])
        require(
            state.state["issuer"] == self.keys[0] and state.state["run"] == self.run,
            "Mixed identity",
        )
        return replace(state, index=info["index"], tip=f"{info['index']}.{digest(envelope)}")

    def verified(self):
        self.assert_build()
        marker = self.witness.witness(self.slot)
        n = int(marker.partition(".")[0])
        require(0 < n <= 16384, "Missing external proof")
        self.vault.confirm(self.run, marker)
        expected = [f"{i:06}" for i in range(1, n + 1)]
        for path in self.copies:
            require(
                path.resolve() == path and sorted(p.name for p in path.iterdir()) == expected,
                "Inventory drift",
            )
        state = Cursor()
        for name in expected:
            a, b = [read(p / name) for p in self.copies]
            row = json.loads(a)
            require(a == b == encode(row).encode(), "Copies disagree")
            state = self.apply(state, row)
        require(state.tip == marker, "Witness rollback")
        require(marker == self.witness.witness(self.slot), "Witness changed")
        self.vault.confirm(self.run, marker)
        return state

    def append(self, prior, op, actor, grant=None):
        self.assert_build()
        event, record = self.vault.event(prior, op, self.run)
        envelope = self.vault.issue(
            "frame",
            transfer=grant,
            run=self.run,
            index=prior.index + 1,
            previous=prior.tip,
            source=self.initial,
            op=op,
            actor=actor,
            event=event,
            record=record,
        )
        state = self.apply(prior, envelope)
        raw = encode(envelope).encode()
        for path in self.copies:
            name = path / f"{state.index:06}"
            immutable(name, raw)
            require(read(name) == raw, "Lost write")
        self.vault.note(self.run, prior.tip, state.tip)
        self.witness.witness(self.slot, prior.tip, state.tip)
        return state


def actor(host):
    require(
        host.role in ("owner", "standby") and re.fullmatch("[a-f0-9-]{36}", host.boot),
        "Invalid execution machine",
    )
    return digest([DOMAIN, host.role, host.boot])


class Gateway:
    """Serialize all lease changes and each actual emission across an exclusive lock."""

    def __init__(self, journal, sink):
        self.log = journal
        self.sink = sink

    def authorize(self, host):
        with hold(self.log.root):
            state = self.log.verified()
            return self.log.vault.issue(
                "transfer",
                run=self.log.run,
                source=self.log.initial,
                actor=actor(host),
                previous=state.tip,
                challenge=secrets.token_hex(16),
            )

    def call(self, host, action, *, grant=None, queued=None):
        packet = host.ask(self.log.slot, action) if queued is None else queued
        require(packet == host.pending and packet is not None, "Response not pending")
        try:
            slot, command, nonce, old = packet
            require(
                (slot, command) == (self.log.slot, action)
                and re.fullmatch("[a-f0-9]{32}", nonce),
                "Crossed request",
            )
            key = actor(host)
            with hold(self.log.root):
                before = self.log.verified()
                state = self._step(before, old, action, key, grant)
        except Exception:
            host.finish()
            raise
        host.finish(state.tip)
        return state

    def _step(self, state, old, op, key, grant):
        if op == "claim":
            self.log.transfer(state, key, grant)
            return self.log.append(state, op, key, grant)
        require(grant is None, "Unused transfer")
        require(old == state.tip and state.actor == key, "Stale lease or disk")
        if op == "status":
            return state
        require(not state.frozen, "No signed delivery")
        if op in ("begin", "deliver", "decision", "close"):
            return self.log.append(state, op, key)
        require(
            op in ("reserve", "unmetered", "tool", "final", "lost", "charged", "filled"),
            "Unknown action",
        )
        p = state.pending
        require(p is not None, "No open session")
        status = state.state["ledger"]
        if op == "lost":
            require(
                not p["requests"] and not status["retry"] and status["extras"] < ledger.RETRIES,
                "Unsupported loss fixture",
            )
        # The gateway is the only transport. A reservation is never an instruction to resend.
        next_state = self.log.append(state, "dispatch", key)
        if op == "reserve":
            return next_state
        current = self.log.verified()
        require(current == next_state and current.actor == key, "No current authority")
        self.log.assert_build()
        self.sink.receive(current.pending["requests"][-1][0])
        if op == "unmetered":
            return current
        return self.log.append(current, op, key)
