"""Host recovery scenarios. Only synthetic records and an unfiltered pipe are used."""

import json
import re
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from cryptography.exceptions import InvalidSignature

from cloud.codex.p15b.common import ROOT
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import digest, encode
from evaluation.development.flash.construction.trial.ledger import require

from .guardian import Gateway, Journal, Vault, hold, immutable
from .image import skeleton
from .passive import Passive
from .state import DOMAIN, MAX_COST, PRICE
from .virtual import Guest, create


@contextmanager
def rejects(expected, exception=ValueError):
    try:
        yield
    except exception as exc:
        if expected and expected not in str(exc):
            raise
    else:
        raise ValueError("Required refusal absent")


class Machines:
    """Disks survive VM termination. No worker can mount another worker's image."""

    def __init__(self, root, tmp):
        self.tmp = tmp
        self.root = root
        self.ram = tmp / "boot"
        image = skeleton(root)
        image.put("init", Path(__file__).with_name("vms.sh").read_bytes(), execute=True)
        image.write(self.ram)
        self.history = set()
        self.live = {}
        self.disks = {k: create(tmp / (k + ".raw")) for k in ("witness", "owner", "standby")}

    def boot(self, role, disk=None):
        require(role not in self.live, "Double boot")
        guest = Guest(self.root, self.ram, disk or self.disks[role], role)
        self.live[role] = guest
        require(guest.boot not in self.history, "Boot reused")
        self.history.add(guest.boot)
        return guest

    def halt(self, role):
        self.live.pop(role).crash()

    def __enter__(self):
        return self

    def __exit__(self, typ, *args):
        try:
            if typ is None:
                for guest in self.live.values():
                    guest.stop()
        finally:
            for guest in self.live.values():
                guest.crash()


class Case:
    def __init__(self, lab, index, host=None):
        self.lab = lab
        self.log = Journal(lab.tmp, index, lab.w, lab.vault, lab.identity)
        self.state = self.log.create()
        self.gateway = Gateway(self.log, lab.sink)
        self.owner = None
        self.count = 0
        lab.cases.append(self)
        if host:
            self.claim(host)

    def claim(self, host, grant=None, queued=None):
        old = self.state
        self.state = self.gateway.call(
            host, "claim", grant=grant or self.gateway.authorize(host), queued=queued
        )
        self.owner = host
        require(
            self.state.budget == old.budget
            and self.state.state["generation"] == old.state["generation"] + 1,
            "Takeover changed accounting",
        )
        return self.state.recovery

    def actions(self, *actions):
        for action in actions:
            if action in {"unmetered", "tool", "final", "lost", "charged", "filled"}:
                # Compute the expected ID from the reserved schedule and request count
                # before invoking the gateway. Never infer success from a dispatch record.
                n = len(self.state.pending["requests"]) + 1
                attempt = self.state.state["closed"] + 1
                self.lab.sink.expected.append(digest([DOMAIN, self.log.run, attempt, n]))
                self.count += 1
            self.state = self.gateway.call(self.owner, action)
        return self.state.recovery

    def refuses(self, action, why, *, guest=None, kind=ValueError, **opts):
        received = self.lab.sink.arrived
        tip = self.state.tip
        with rejects(why, kind):
            self.gateway.call(guest or self.owner, action, **opts)
        require(self.lab.sink.arrived == received and self.state.tip == tip, "Denial emitted")
        self.lab.denied += 1

    def review(self):
        require(self.log.verified() == self.state, "Audit failed")
        if self.owner:
            require(self.gateway.call(self.owner, "status") == self.state, "Unreadable state")
        self.lab.sink.check()

    def finish(self, last="final"):
        require(
            self.actions("begin", last, "deliver", "decision", "close") == "CLOSED",
            "Incomplete attempt",
        )


class Lab:
    def __init__(self, tmp, machines, sink, identity):
        self.tmp = tmp
        self.m = machines
        self.sink = sink
        self.identity = identity
        self.vault = Vault(tmp / "issuer")
        self.cases = []
        self.denied = 0
        self.w = machines.boot("witness")
        self.a = machines.boot("owner")
        self.b = machines.boot("standby")
        print("BOOTED 3", flush=True)

    def connect(self, disk=None):
        self.w = self.m.boot("witness", disk)
        for case in self.cases:
            case.log.witness = self.w

    def power_cut(self, items):
        before = {c: c.state.tip for c in items}
        self.m.halt("owner")
        for case in items:
            case.claim(self.b)
        self.a = self.m.boot("owner")
        for case in items:
            packet = self.a.ask(case.log.slot, "final")
            require(packet[-1] == before[case], "Old worker disk changed")
            case.refuses("final", "Stale lease", guest=self.a, queued=packet)
            case.review()

    def stops(self):
        scenarios = [
            ((), "READY", 0),
            (("begin",), "FROZEN", 0),
            (("begin", "reserve"), "FROZEN", 0),
            (("begin", "unmetered"), "FROZEN", 1),
            (("begin", "tool"), "FROZEN", 1),
            (("begin", "final"), "FROZEN", 1),
            (("begin", "final", "deliver"), "DECIDE_ONLY", 1),
            (("begin", "final", "deliver", "decision"), "CLOSE_ONLY", 1),
            (("begin", "final", "deliver", "decision", "close"), "CLOSED", 1),
            (("begin", "lost", "deliver"), "DECIDE_ONLY", 1),
            (("begin", "lost"), "FROZEN", 1),
        ]
        items = []
        for index, (steps, _, n) in enumerate(scenarios, 1):
            c = Case(self, index, self.a)
            c.actions(*steps)
            require(c.count == n, "Unexpected arrivals")
            items.append(c)
        initial = self.sink.check()
        require(initial == 8, "Incorrect fault sequence")
        self.power_cut(items)
        require(initial == self.sink.check(), "Replay during handover")
        for case, (_, target, expected) in zip(items, scenarios, strict=True):
            require(case.state.recovery == target, "Changed recovery")
            if target == "FROZEN":
                for op in ("begin", "final", "deliver", "decision", "close"):
                    case.refuses(op, "No signed delivery")
                require(case.state.budget[1] == ledger.CAP, "Released pending funds")
            elif target == "READY":
                case.finish()
                expected += 1
            else:
                if target == "DECIDE_ONLY":
                    case.refuses("final", "Already finished")
                    case.actions("decision")
                if target in {"DECIDE_ONLY", "CLOSE_ONLY"}:
                    case.refuses("decision", "Conflicting decision")
                    case.actions("close")
                case.refuses("close", "No pending attempt")
                if case.state.state["ledger"]["retry"]:
                    require(case.state.budget == (ledger.CAP, ledger.CAP), "Released loss")
                    case.actions("begin")
                    case.refuses("lost", "Unsupported loss fixture")
                    case.actions("final", "deliver", "decision", "close")
                    expected += 1
                    require(case.state.state["ledger"]["extras"] == 1, "Undebited retry")
                require(case.state.state["ledger"]["done"] == 1, "Double close")
            require(case.count == expected, "Extra transport")
            case.review()
        require(self.sink.check() == 10, "Missing recovery")
        print("STOPS 11 FROZEN 6 RECEIVED 10", flush=True)

    def overlap(self):
        case = Case(self, 20)
        a, b = self.a, self.b
        g = case.gateway
        one, two = g.authorize(a), g.authorize(b)
        first = a.ask(20, "claim")
        second = b.ask(20, "claim")
        case.claim(a, one, first)
        case.refuses("claim", "", kind=InvalidSignature, guest=b, grant=two, queued=second)
        case.refuses("claim", "", kind=InvalidSignature, grant=one)
        case.actions("begin")
        stale = a.ask(20, "final")
        case.claim(b)
        case.refuses("final", "Stale lease", guest=a, queued=stale)
        case.refuses("final", "No signed delivery")
        case.review()
        require(case.count == 0 and case.state.frozen, "Queued dispatch escaped")

        case = Case(self, 21, a)
        case.actions("begin")
        prior = case.gateway.authorize(b)
        queued = b.ask(21, "claim")
        case.actions("final", "deliver")
        case.refuses("claim", "", kind=InvalidSignature, guest=b, grant=prior, queued=queued)
        require(case.claim(b) == "DECIDE_ONLY", "Missed delivered result")
        case.actions("decision", "close")
        case.refuses("begin", "Stale lease", guest=a)
        require(case.count == 1, "Competing dispatch")
        case.review()
        print("BOTH_ORDERS_OK", flush=True)

    def faults(self):
        c = Case(self, 22, self.a)
        previous = c.state
        copy = self.tmp / "old-witness.raw"
        shutil.copyfile(self.w.disk, copy)
        c.actions("begin")
        present = c.state
        slot = c.log.slot
        with rejects("Stale witness compare"):
            self.w.witness(slot, previous.tip, present.tip)
        with rejects("Stale witness compare"):
            self.w.witness(slot, present.tip, previous.tip)
        # Loss of the external witness is not permission to use a local copy.
        self.m.halt("witness")
        c.refuses("final", "", kind=(BrokenPipeError, ValueError, OSError))
        self.connect(copy)
        c.refuses("final", "Signer tip changed")
        paths = [p / f"{present.index:06}" for p in c.log.copies]
        saved = [x.with_name("removed-" + str(i)) for i, x in enumerate(paths)]
        saved = [self.tmp / p.name for p in saved]
        for path, backup in zip(paths, saved, strict=True):
            path.rename(backup)
        # Even a consistent rollback of both copies and the witness disk is refused.
        c.refuses("final", "Signer tip changed")
        self.m.halt("witness")
        self.connect()
        c.refuses("final", "Inventory drift")
        for path, backup in zip(paths, saved, strict=True):
            backup.rename(path)
        c.review()
        print("WITNESS_RECOVERED", flush=True)
        self.vault.available = False
        c.refuses("final", "Issuer or source drift")
        self.vault.available = True
        issuer = self.vault
        c.log.vault = Vault(self.tmp / "alternate")
        c.refuses("final", "Issuer or source drift")
        c.log.vault = issuer
        c.log.identity = lambda: "0" * 64
        c.refuses("final", "Issuer or source drift")
        c.log.identity = self.identity
        with hold(c.log.root):
            c.refuses("final", "", kind=BlockingIOError)
        crossed = self.a.ask(slot, "status")
        c.refuses("final", "Crossed request", queued=crossed)
        c.refuses("final", "Response not pending", queued=crossed)
        # An earlier record, not just the latest one, must still verify.
        paths = [p / "000001" for p in c.log.copies]
        for i, x in enumerate(paths):
            x.rename(saved[i])
            raw = saved[i].read_bytes()
            envelope = json.loads(raw)
            signature = envelope["signature"]
            envelope["signature"] = ("0" if signature[0] != "0" else "1") + signature[1:]
            immutable(x, encode(envelope).encode())
            if i == 0:
                c.refuses("final", "Copies disagree")
        c.refuses("final", "", kind=InvalidSignature)
        for path, backup in zip(paths, saved, strict=True):
            backup.replace(path)
        c.refuses("decision", "No signed delivery")
        require(c.count == 0, "Arrival while blocked")
        c.actions("final", "deliver", "decision", "close")
        c.review()
        print("CORRUPTION_REFUSED", flush=True)

    def frozen(self):
        case = Case(self, 38, self.a)
        for i in range(37):
            case.finish()
            if i in {9, 19, 29}:
                print("SYNTHETIC_CLOSED", i + 1, flush=True)
        case.actions("begin", *(["tool"] * 10))
        require(
            case.state.pending["position"] == 38 and len(case.state.pending["receipts"]) == 10,
            "Different interruption",
        )
        case.refuses("decision", "No signed delivery")
        self.power_cut([case])
        require(
            case.state.recovery == "FROZEN" and case.state.state["closed"] == 37,
            "In-flight not frozen",
        )
        for action in ("begin", "final", "deliver", "decision", "close", "lost"):
            case.refuses(action, "No signed delivery")
        require(
            case.state.budget == (PRICE * 47, PRICE * 46 + ledger.CAP), "Reservation changed"
        )
        require(
            case.state.state["sent"] == case.count == self.sink.check() == 47,
            "Unexpected replay",
        )
        case.review()
        print("SYNTHETIC_CLOSED 37 SLOT 38 FROZEN ARRIVALS 47", flush=True)

    def clone(self):
        c = Case(self, 23, self.a)
        c.actions("begin")
        image = self.tmp / "cloned-owner.raw"
        shutil.copyfile(self.a.disk, image)
        old = self.a.boot
        self.m.halt("owner")
        self.a = self.m.boot("owner", image)
        packet = self.a.ask(23, "final")
        # Even a byte-perfect copy with a matching tip is not the authorized boot.
        require(self.a.boot != old and packet[-1] == c.state.tip, "Clone missing latest tip")
        c.refuses("final", "Stale lease", guest=self.a, queued=packet)
        require(c.claim(self.b) == "FROZEN", "Clone must not grant recovery")
        c.refuses("final", "No signed delivery")
        require(c.count == 0, "Clone copied authority")
        c.review()
        print("CLONE_REFUSED", flush=True)

    def headroom(self):
        # An accounting boundary fixture, not an accepted model prompt.
        c = Case(self, 99, self.a)
        count = (ledger.LIMIT - ledger.CAP) // MAX_COST
        require(count == 30, "Unexpected boundary")
        for i in range(count):
            c.finish("filled")
            if (i + 1) % 10 == 0:
                print("BOUNDARY_CLOSED", i + 1, flush=True)
        c.actions("begin", "charged")
        before = c.state
        require(
            before.budget == ((count + 1) * MAX_COST, count * MAX_COST + ledger.CAP),
            "Wrong bound",
        )
        require(
            before.budget[0] + ledger.CAP > ledger.LIMIT >= before.budget[1],
            "Different boundary",
        )
        c.refuses("final", "Dispatch rejected")
        require(c.log.verified() == before, "Reservation changed after rejection")
        self.power_cut([c])
        c.refuses("begin", "No signed delivery")
        require(
            c.state.frozen and c.state.budget == before.budget and c.count == count + 1,
            "Budget bypass",
        )
        c.review()
        print("BOUNDARY_DENIED", flush=True)

    def schedule(self):
        case = Case(self, 72, self.a)
        losses = {1, 11, 23, 35, 49, 71}
        for pos in range(1, 73):
            if pos in losses:
                case.finish("lost")
                require(case.state.state["ledger"]["retry"], "Retry not registered")
            case.actions("begin")
            if pos == 72:
                case.refuses("lost", "Unsupported loss fixture")
            case.actions("final", "deliver")
            if pos in {13, 42, 69}:
                other = self.b if case.owner is self.a else self.a
                require(case.claim(other) == "DECIDE_ONLY", "Missing delivery")
            case.actions("decision", "close")
            if pos % 12 == 0:
                print("SCHEDULE", pos, "ARRIVED", self.sink.check(), flush=True)
        case.refuses("begin", "No new position")
        case.refuses("final", "No open session")
        case.review()
        booked = case.state.state["ledger"]
        require(
            booked["done"] == 72
            and booked["extras"] == 6
            and not booked["retry"]
            and case.count == case.state.state["closed"] == case.state.state["sent"] == 78
            and booked["spent"] == 72 * PRICE + 6 * ledger.CAP,
            "Mismatched accounting",
        )
        print("FULL_SCHEDULE_OK", flush=True)


def statement(lab, mode):
    version = lab.identity()
    items = []
    for case in lab.cases:
        state = case.log.verified()
        require(case.log.initial == version and state == case.state, "Changed final ledger")
        paid, ceiling = state.budget
        items.append(
            dict(
                slot=case.log.slot,
                length=state.index,
                tip=state.tip,
                blocked=state.frozen,
                sent=state.state["sent"],
                closed=state.state["closed"],
                charged=paid,
                ceiling=ceiling,
            )
        )
    proof = lab.vault.issue(
        "observer",
        source=version,
        mode=mode,
        items=items,
        issuer=lab.vault.issuer,
        arrivals=digest(lab.sink.expected),
    )
    return dict(
        proof=proof, keys=[lab.vault.issuer, lab.vault.signer], source=version, mode=mode
    )


def independently_check(lab, mode):
    # Only public keys and the signed statement cross stdin. Read-only namespace,
    # no private signer state, no underlying disks, no Docker, no network.
    payload = statement(lab, mode)
    rt = Path(sys.executable).resolve().parents[1]
    cmd = [
        "/usr/bin/bwrap",
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--new-session",
        "--die-with-parent",
        "--cap-drop",
        "ALL",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--ro-bind",
        rt,
        rt,
        "--ro-bind",
        ROOT,
        ROOT,
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--chdir",
        ROOT,
        "--ro-bind",
        lab.sink.path,
        "/evidence/observer",
    ]
    for case in lab.cases:
        path = case.log.root
        cmd.extend(["--ro-bind", path, "/evidence/" + path.name])
    cmd.extend(
        [
            "--remount-ro",
            "/",
            "--clearenv",
            "--setenv",
            "LANG",
            "C.UTF-8",
            "--",
            sys.executable,
            "-B",
            "-m",
            "cloud.codex.p20.recovery.audit",
        ]
    )
    raw = subprocess.run(
        cmd, input=encode(payload).encode(), env={}, capture_output=True, timeout=300
    )
    if raw.returncode != 0:
        frames = re.findall(rb'/audit[.]py", line ([0-9]{1,5}),', raw.stderr)
        print("REVIEW_STOP", raw.returncode, *[int(n) for n in frames], flush=True)
    require(
        raw.returncode == 0 and raw.stdout == f"RECONSTRUCTED {lab.sink.arrived}\n".encode(),
        "Independent evidence reconstruction failed",
    )
    print("RECONSTRUCTED", lab.sink.arrived, flush=True)


def exercise(mode, root, tmp, identity):
    with Machines(root, tmp) as machines, Passive(tmp / "observer") as sink:
        lab = Lab(tmp, machines, sink, identity)
        if mode == "cuts":
            lab.stops()
            lab.overlap()
            lab.faults()
            lab.clone()
        elif mode == "synthetic":
            lab.frozen()
        elif mode == "headroom":
            lab.headroom()
        elif mode == "schedule":
            lab.schedule()
        else:
            raise ValueError("Unknown test")
        count = sink.check()
        require(
            count == {"cuts": 12, "synthetic": 47, "schedule": 78, "headroom": 31}[mode],
            "Incorrect count",
        )
        boots = len(machines.history)
        frames = sum(c.state.index for c in lab.cases)
        independently_check(lab, mode)
    print(
        "VERIFIED",
        mode,
        "BOOTS",
        boots,
        "JOURNAL",
        frames,
        "ARRIVALS",
        count,
        "DUPLICATES",
        0,
        "REJECTIONS",
        lab.denied,
        flush=True,
    )
