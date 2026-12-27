"""Offline two-copy witness. The independent P1.7 signer retains the live, monotonic tip.

A request records its intent before asking for a signature. The replica must be durable
before the independent receipt can be published. Neither copy grants a transport.
"""

import json
import re
from pathlib import Path

from cloud.codex.p15 import claim, gate, identity
from cloud.codex.p15b.common import save
from cloud.codex.p17.authority import Witness, advance
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import digest, encode
from evaluation.development.flash.construction.trial.ledger import require

from .live import status

ROOT = Path("/journal")
VERSION = "p18-loopback-journal-v1"
MAX_EVENTS = 16384
MAX_FILE = 512 * 1024


def exact(path, expected):
    identity.check(path)
    require(
        path.stat().st_size <= MAX_FILE and path.read_bytes() == encode(expected).encode(),
        "Evidence differs",
    )


def read_signed(path, public, prior):
    identity.check(path)
    require(path.stat().st_size <= MAX_FILE, "Oversized evidence")
    raw = path.read_bytes()
    item = json.loads(raw, object_pairs_hook=gate.no_duplicates)
    require(encode(item).encode() == raw, "Noncanonical evidence")
    claim.verify(item, public, checked(prior, item["payload"]["event"]))
    return item


def checked(head, event):
    """Keep the original state machine and restrict signed sub-payloads at the replica."""
    action = event["action"]
    if action == "dispatch":
        ticket = event["ticket"]["payload"]
        require(
            set(ticket) == {"lease", "route", "spec", "version"}
            and ticket["route"] == gate.ENDPOINT
            and ticket["version"] == gate.VERSION
            and re.fullmatch("[a-f0-9]{64}", ticket["spec"]),
            "Unexpected grant",
        )
    elif action == "receipt":
        proof = event["proof"]["payload"]
        keys = {"grant", "n", "step"}
        if proof["step"] == "lost":
            require(
                set(proof) == keys | {"upper"} and ledger.integer(proof["upper"]),
                "Invalid loss",
            )
        else:
            require(
                set(proof) == keys | {"charge", "usage", "why", "model", "reply_sha256"}
                and ledger.integer(proof["charge"])
                and proof["why"]
                in {"end_turn", "stop_sequence", "max_tokens", "tool_use", "refusal"},
                "Invalid settlement",
            )
    result = advance(head, event)
    require(result["serial"] <= MAX_EVENTS, "Journal full")
    return result


def intent(payload):
    return dict(serial=payload["serial"], prior=payload["prior"], expected=digest(payload))


def seal(record):
    return dict(serial=record["payload"]["serial"], record=digest(record))


def peers(root, anchor):
    identity.check(ROOT, directory=True)
    for path in (root, anchor.root):
        identity.check(path, directory=True)
    require(
        root.parent == ROOT
        and anchor.root.parent == Path("/tmp")
        and root.stat().st_dev != anchor.root.stat().st_dev
        and re.fullmatch("[a-f0-9]{64}", anchor.public),
        "Separate storage required",
    )
    return dict(version=VERSION, public=anchor.public, mirror=str(root), live=str(anchor.root))


def initialize(root, anchor):
    require(anchor.current() is None, "Already initialized")
    identity_data = peers(root, anchor)
    require(not list(root.iterdir()), "Nonempty replica")
    for path in (root / "records", root / "intents", anchor.root / "confirmed"):
        path.mkdir(mode=0o700)
        identity.sync(path.parent)
    save(root / "binding", identity_data)
    save(anchor.root / "binding", identity_data)
    identity.sync(ROOT)


def inventory(folder):
    identity.check(folder, directory=True)
    entries = {p.name for p in folder.iterdir()}
    n = len(entries)
    require(
        n <= MAX_EVENTS and entries == {f"{i:06d}" for i in range(1, n + 1)}, "Inventory gap"
    )
    return n


class Journal:
    """Only the broker process may modify the replica. On an ambiguous write, stop."""

    def __init__(self, root: Path, anchor: Witness, *, audit_only=False):
        self.root = root
        self.anchor = anchor
        self.records = root / "records"
        self.live = anchor.root / "records"
        self.pending = root / "intents"
        self.confirmed = anchor.root / "confirmed"
        self.tip = None
        self.stopped = False
        self.repaired = False
        self.reload(repair=not audit_only)

    def bindings(self):
        descriptor = peers(self.root, self.anchor)
        exact(self.root / "binding", descriptor)
        exact(self.anchor.root / "binding", descriptor)
        for path in (self.pending, self.records, self.live, self.confirmed):
            identity.check(path, directory=True)

    def reload(self, *, repair=False):
        self.bindings()
        end = self.anchor.current()
        count = end["payload"]["serial"] if end else 0
        intents, copies, primary, confirmed = map(
            inventory, (self.pending, self.records, self.live, self.confirmed)
        )
        require(
            primary == intents == count and 0 <= confirmed <= copies <= count <= confirmed + 1,
            "Unresolved intent or rollback",
        )
        released = status(self.anchor)
        require((released["serial"] if released else 0) == confirmed, "Release rollback")
        prior = None
        for i in range(1, count + 1):
            label = f"{i:06d}"
            record = read_signed(self.live / label, self.anchor.public, prior)
            exact(self.pending / label, intent(record["payload"]))
            if i <= copies:
                exact(self.records / label, record)
            if i <= confirmed:
                exact(self.confirmed / label, seal(record))
            if i == confirmed:
                require(seal(record) == released, "Release drift")
            prior = record
        require(encode(end) == encode(prior) == encode(self.anchor.current()), "Witness drift")
        # A released event is never recreated. Only the last unreleased event
        # can be completed, and only from its signed original and matching intent.
        if confirmed < count:
            require(repair, "Unconfirmed prefix")
            label = f"{count:06d}"
            if copies < count:
                save(self.records / label, prior)
            status(self.anchor, prior)
            self.repaired = True
        self.tip = end
        self.verify_current()

    def verify_current(self):
        self.bindings()
        require(
            status(self.anchor) == (seal(self.tip) if self.tip else None), "Unconfirmed tip"
        )
        if self.tip is not None:
            label = f"{self.tip['payload']['serial']:06d}"
            exact(self.pending / label, intent(self.tip["payload"]))
            exact(self.records / label, self.tip)
            exact(self.live / label, self.tip)
            exact(self.confirmed / label, seal(self.tip))

    def handle(self, packet, relay, interrupt):
        require(not self.stopped, "Restart required")
        require(
            set(packet) == {"challenge", "request"}
            and re.fullmatch("[a-f0-9]{64}", packet["challenge"]),
            "Invalid challenge",
        )
        req = packet["request"]
        self.verify_current()
        write = encode(req) != encode({"read": True})
        if write:
            require(
                set(req) == {"compare", "event"} and req["compare"] == digest(self.tip),
                "Stale compare",
            )
            event = req["event"]
            if event["action"] in {"claim", "begin", "dispatch", "decision", "close"}:
                # A successful handoff cannot vouch for files at a later send.
                # Preserve a valid receipt even if older data needs to be reviewed.
                self.reload()
                require(req["compare"] == digest(self.tip), "Stale claimant")
            payload = checked(self.tip, event)
            label = f"{payload['serial']:06d}"
            self.stopped = True
            save(self.pending / label, intent(payload))
            interrupt(event, "intent")
        reply = relay(self.anchor, packet)
        require(set(reply) == {"proof", "record"}, "No confirmation")
        item = reply["record"]
        proof = dict(challenge=packet["challenge"], request=digest(req), tip=digest(item))
        claim.verify(reply["proof"], self.anchor.public, proof)
        if write:
            claim.verify(item, self.anchor.public, payload)
            exact(self.live / label, item)
            interrupt(event, "signed")
            save(self.records / label, item)
            interrupt(event, "copied")
            status(self.anchor, item)
            self.tip = item
            self.verify_current()
            interrupt(event, "confirmed")
            self.stopped = False
        else:
            require(encode(item) == encode(self.tip), "Unverified local tip")
        return reply
