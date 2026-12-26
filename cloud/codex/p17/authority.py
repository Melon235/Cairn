"""Single-host test witness. No provider, signer export, network route or reset command."""

import fcntl
import os
import re
import secrets
import socket
import socketserver
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloud.codex.p15 import claim, identity
from cloud.codex.p15b.common import PATH, read, receive, save, send
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import digest, encode
from evaluation.development.flash.construction.trial.ledger import require


def _digest(s):
    return isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s)


def _next(prior, event):
    """Independently bound authorizations, then compare the host's settlement."""
    action = event["action"]
    if prior is None:
        require(
            action == "start"
            and set(event) == {"action", "run", "issuer"}
            and _digest(event["run"])
            and _digest(event["issuer"]),
            "Start required",
        )
        return dict(
            run=event["run"],
            issuer=event["issuer"],
            generation=0,
            contracts={},
            closed=0,
            sent=0,
            ledger=ledger.reconcile([]),
            pending=None,
        )
    s = prior["ledger"]
    pending = prior["pending"]
    if action == "claim":
        require(set(event) == {"action"}, "Bad claim")
        return dict(prior, generation=prior["generation"] + 1)
    if action == "begin":
        require(
            pending is None
            and set(event) == {"action", "contract"}
            and _digest(event["contract"]),
            "Unresolved attempt",
        )
        number = prior["closed"] + 1
        slot = ledger.check_position(s["done"], number, s["extras"], s["retry"], s["spent"])
        entry = ledger.SCHEDULE[s["done"]]
        key = f"{entry['feature']}.{entry['stage']}"
        contracts = prior["contracts"].copy()
        require(
            contracts.setdefault(key, event["contract"]) == event["contract"], "Contract drift"
        )
        return dict(
            prior,
            contracts=contracts,
            pending=dict(
                attempt=number,
                position=s["done"] + 1,
                slot=slot,
                contract=event["contract"],
                requests=[],
                receipts=[],
                charged=0,
                output=0,
                lost=False,
                grant=None,
                lease=None,
                decision=None,
            ),
        )
    require(pending is not None, "No pending attempt")
    requests = pending["requests"]
    if action == "dispatch":
        n = len(requests) + 1
        ceiling = event["ceiling"]
        ticket = event["ticket"]
        claim.verify(ticket, prior["issuer"], ticket["payload"])
        require(
            set(event) == {"action", "lease", "grant", "body", "ceiling", "n", "ticket"}
            and ticket["payload"]["lease"] == event["lease"]
            and digest(ticket) == event["grant"]
            and _digest(event["grant"])
            and pending["grant"] in (None, event["grant"])
            and len(pending["receipts"]) == len(requests)
            and not pending["lost"]
            and pending["output"] + 2048 <= 24576
            and _digest(event["body"])
            and _digest(event["lease"])
            and pending["lease"] in (None, event["lease"])
            and pending["decision"] is None
            and ledger.integer(event["n"])
            and n == event["n"] <= 24
            and ledger.integer(ceiling)
            and s["spent"] + pending["charged"] + ledger.CAP == ceiling <= ledger.LIMIT,
            "Dispatch rejected",
        )
        updated = dict(
            pending,
            grant=event["grant"],
            lease=event["lease"],
            requests=[*requests, [event["body"], ceiling]],
        )
        return dict(prior, sent=prior["sent"] + 1, pending=updated)
    if action == "receipt":
        envelope = event["proof"]
        bill = envelope["payload"]
        claim.verify(envelope, prior["issuer"], bill)
        require(
            set(event) == {"action", "proof"}
            and len(pending["receipts"]) + 1 == len(requests) == bill["n"]
            and ledger.integer(bill["n"])
            and bill["grant"] == pending["grant"]
            and not pending["lost"],
            "Unexpected receipt",
        )
        lost = bill["step"] == "lost"
        if lost:
            require(bill["upper"] == ledger.CAP, "Missing worst-case hold")
            cost, output = ledger.CAP, 0
        else:
            require(
                bill["step"] == "settled"
                and bill["model"].lower() in ledger.MODELS
                and _digest(bill["reply_sha256"]),
                "Unknown reply",
            )
            cost, output = ledger.price(bill["usage"]), bill["usage"]["output_tokens"]
            require(
                ledger.integer(cost) and cost == bill["charge"] <= ledger.CAP, "Tariff mismatch"
            )
        updated = dict(
            pending,
            receipts=[*pending["receipts"], digest(envelope)],
            lost=lost,
            charged=pending["charged"] + cost,
            output=pending["output"] + output,
        )
        return dict(prior, pending=updated)
    if action == "decision":
        require(
            set(event) == {"action", "record"}
            and len(pending["receipts"]) == len(requests)
            and requests
            and pending["decision"] is None
            and _digest(event["record"]),
            "Conflicting decision",
        )
        return dict(prior, pending=dict(pending, decision=event["record"]))
    require(
        action == "close"
        and set(event) == {"action", "chain", "decision", "cost", "lost"}
        and pending["decision"]
        and event["decision"] == pending["decision"]
        and _digest(event["chain"])
        and type(event["lost"]) is bool,
        "Decision needed",
    )
    cost, lost = event["cost"], event["lost"]
    require(
        ledger.integer(cost)
        and cost == pending["charged"]
        and lost == pending["lost"]
        and requests[-1][1] - ledger.CAP
        <= s["spent"] + cost
        <= requests[-1][1]
        <= ledger.LIMIT,
        "Settlement outside reservation",
    )
    if lost:
        require(
            not s["retry"]
            and len(requests) == 1
            and cost == ledger.CAP
            and s["extras"] < ledger.RETRIES,
            "Retry exhausted",
        )
    after = dict(
        done=s["done"] + int(not lost),
        extras=s["extras"] + int(s["retry"]),
        retry=lost,
        spent=s["spent"] + cost,
        chain=event["chain"],
    )
    return dict(prior, closed=prior["closed"] + 1, ledger=after, pending=None)


def advance(head, event):
    previous = head["payload"] if head else None
    state = _next(previous["state"] if previous else None, event)
    return dict(
        serial=previous["serial"] + 1 if previous else 1,
        prior=digest(head),
        event=event,
        state=state,
    )


def _file(root, n):
    return root / "records" / f"{n:06d}"


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            self.connection.settimeout(10)
            packet = receive(self.rfile)
            challenge, request = packet["challenge"], packet["request"]
            require(_digest(challenge), "Missing challenge")
            tip = self.server.tip
            if tip:
                # The live witness never adopts a rolled-back disk tip.
                require(
                    read(_file(self.server.root, tip["payload"]["serial"])) == tip, "Tip lost"
                )
            if request != {"read": True}:
                require(
                    set(request) == {"compare", "event"} and request["compare"] == digest(tip),
                    "Stale writer",
                )
                if request["event"]["action"] == "claim":
                    # Detect an older missing or damaged record as well as a rolled-back tip.
                    serial = tip["payload"]["serial"]
                    require(
                        len(list((self.server.root / "records").iterdir())) == serial,
                        "Witness inventory",
                    )
                    expected = digest(tip)
                    for i in range(serial, 0, -1):
                        record = read(_file(self.server.root, i))
                        require(digest(record) == expected, "Witness history changed")
                        expected = record["payload"]["prior"]
                    require(expected == digest(None), "Witness history changed")
                payload = advance(tip, request["event"])
                tip = claim.signed(payload, self.server.key)
                save(_file(self.server.root, payload["serial"]), tip)
                self.server.tip = tip
            proof = dict(challenge=challenge, request=digest(request), tip=digest(tip))
            send(dict(record=tip, proof=claim.signed(proof, self.server.key)), self.wfile)
        except Exception:
            send({"error": "REFUSED"}, self.wfile)


def _isolated():
    require(
        __debug__
        and not identity.ROOT.exists()
        and not Path("/run/docker.sock").exists()
        and {n for _, n in socket.if_nameindex()} == {"lo"}
        and not {"DEEPSEEK_API_KEY", "OPENAI_API_KEY", "HTTPS_PROXY", "CAIRN_DSN"}
        & os.environ.keys(),
        "Disconnected tests only",
    )


@dataclass(frozen=True)
class Witness:
    root: Path
    public: str

    def _call(self, request):
        with socket.socket(socket.AF_UNIX) as stream:
            stream.settimeout(10)
            stream.connect(str(self.root / "control"))
            with stream.makefile("rwb") as pipe:
                challenge = secrets.token_hex(32)
                send(dict(challenge=challenge, request=request), pipe)
                reply = receive(pipe)
        require(set(reply) == {"record", "proof"}, "Witness refused")
        result = reply["record"]
        claim.verify(
            reply["proof"],
            self.public,
            dict(challenge=challenge, request=digest(request), tip=digest(result)),
        )
        if result is not None:
            claim.verify(result, self.public, result["payload"])
        return result

    def current(self):
        return self._call(dict(read=True))

    def append(self, head, action, **data):
        event = dict(action=action, **data)
        expected = advance(head, event)
        record = self._call(dict(compare=digest(head), event=event))
        claim.verify(record, self.public, expected)
        return record

    @contextmanager
    def exclusive(self):
        # Held across the actual transport call. A competing handoff cannot race a send.
        identity.check(self.root, directory=True)
        fd = os.open(self.root, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)

    def audit(self):
        """Recheck every independently signed event, including its order and transitions."""
        end = self.current()
        count = end["payload"]["serial"]
        require(
            set((self.root / "records").iterdir())
            == {_file(self.root, n) for n in range(1, count + 1)},
            "Witness inventory",
        )
        prior = None
        events = []
        for n in range(1, count + 1):
            item = read(_file(self.root, n))
            event = item["payload"]["event"]
            claim.verify(item, self.public, advance(prior, event))
            events.append(event)
            prior = item
        require(encode(prior) == encode(end), "Witness diverged")
        return events


@contextmanager
def witness():
    """Identity lives only in this separate test process. Unavailable means stop."""
    _isolated()
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="anchor-") as tmp:
        root = Path(tmp)
        with subprocess.Popen(
            [sys.executable, "-Bm", "cloud.codex.p17.authority", tmp],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"PATH": PATH, "HOME": "/tmp", "LANG": "C.UTF-8"},
        ) as proc:
            try:
                pub = receive(proc.stdout)
                require(_digest(pub), "No witness")
                yield Witness(root, pub)
            finally:
                proc.terminate()
                proc.wait(timeout=10)


if __name__ == "__main__":
    _isolated()
    os.umask(0o077)
    root = Path(sys.argv[1])
    identity.check(root, directory=True)
    (root / "records").mkdir(mode=0o700)
    identity.sync(root)
    with socketserver.UnixStreamServer(str(root / "control"), _Handler) as server:
        server.root = root
        server.tip = None
        server.key = Ed25519PrivateKey.generate()
        send(server.key.public_key().public_bytes_raw().hex())
        server.serve_forever()
