"""Test-only signer with an independent release counter. No key export or reset endpoint."""

import os
import re
import secrets
import select
import socket
import socketserver
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloud.codex.p15 import claim, identity
from cloud.codex.p15b.common import PATH, read, receive, save, send
from cloud.codex.p17.authority import Witness, _Handler, _isolated
from evaluation.development.flash.construction.trial.base import digest
from evaluation.development.flash.construction.trial.ledger import require

DOMAIN = "p18-replica-release-v1"


def status(anchor, record=None):
    request = dict(nonce=secrets.token_hex(32), release=digest(record) if record else None)
    with socket.socket(socket.AF_UNIX) as stream:
        stream.settimeout(9)
        stream.connect(str(anchor.root / "release"))
        with stream.makefile("rwb") as pipe:
            send(request, pipe)
            proof = receive(pipe)
    require(set(proof) == {"payload", "signature"}, "Release unavailable")
    result = proof["payload"]["latest"]
    claim.verify(
        proof, anchor.public, dict(domain=DOMAIN, request=digest(request), latest=result)
    )
    if record:
        require(
            result == dict(serial=record["payload"]["serial"], record=digest(record)),
            "Confirmation mismatch",
        )
    return result


class Release(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(10)
        try:
            packet = receive(self.rfile)
            require(
                set(packet) == {"nonce", "release"}
                and re.fullmatch("[a-f0-9]{64}", packet["nonce"]),
                "Invalid release request",
            )
            live = self.server.live
            if live.latest:
                last = live.root / "confirmed" / f"{live.latest['serial']:06d}"
                self.verify(last, live.latest)
            if packet["release"] is not None:
                item = live.tip
                require(item is not None and packet["release"] == digest(item), "Wrong record")
                serial = item["payload"]["serial"]
                require(
                    serial == (live.latest["serial"] + 1 if live.latest else 1),
                    "Unordered release",
                )
                self.confirm(live, item, serial)
            value = dict(domain=DOMAIN, request=digest(packet), latest=live.latest)
            reply = claim.signed(value, live.key)
        except Exception:
            reply = {"error": "REFUSED"}
        send(reply, self.wfile)

    @staticmethod
    def verify(path, expected):
        # Local imports keep the signing process on the same checked disk format.
        from .journal import exact

        exact(path, expected)

    def confirm(self, live, item, serial):
        from .journal import ROOT, intent, peers, seal

        desc = read(live.root / "binding")
        mirror = Path(desc["mirror"])
        require(mirror.parent == ROOT, "Outside replica store")
        anchor = Witness(live.root, live.key.public_key().public_bytes_raw().hex())
        require(desc == peers(mirror, anchor), "Wrong replica")
        self.verify(mirror / "binding", desc)
        label = f"{serial:06d}"
        for root in (live.root, mirror):
            self.verify(root / "records" / label, item)
        self.verify(mirror / "intents" / label, intent(item["payload"]))
        stamp = seal(item)
        save(live.root / "confirmed" / label, stamp)
        # Only advance after fsync. A failure after this point never permits re-release.
        live.latest = stamp


class Server(socketserver.UnixStreamServer):
    def handle_error(self, request, client_address):
        return


def serve(root):
    _isolated()
    identity.check(root, directory=True)
    (root / "records").mkdir(mode=0o700)
    identity.sync(root)
    with (
        Server(str(root / "control"), _Handler) as live,
        Server(str(root / "release"), Release) as receipt,
    ):
        live.root = root
        live.tip = None
        live.latest = None
        live.key = Ed25519PrivateKey.generate()
        receipt.live = live
        send(live.key.public_key().public_bytes_raw().hex())
        # Serialize both operations. The standard P1.7 transition server retains
        # its own tip, separate from the last signed event released to a caller.
        while True:
            for server in select.select([live, receipt], [], [])[0]:
                server.handle_request()


@contextmanager
def signer():
    _isolated()
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="anchor-") as tmp:
        with subprocess.Popen(
            [sys.executable, "-Bm", "cloud.codex.p18.live", tmp],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"PATH": PATH, "HOME": "/tmp", "LANG": "C.UTF-8"},
        ) as proc:
            try:
                require(select.select([proc.stdout], [], [], 30)[0], "No authority response")
                key = receive(proc.stdout)
                require(re.fullmatch("[a-f0-9]{64}", key), "Unexpected authority")
                yield Witness(Path(tmp), key)
            finally:
                proc.terminate()
                proc.wait(timeout=10)


if __name__ == "__main__":
    os.umask(0o077)
    serve(Path(sys.argv[1]))
