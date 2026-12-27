"""Replaceable local witness broker. Signing stays in a different, live process."""

import fcntl
import os
import select
import socket
import socketserver
import stat
import subprocess
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from cloud.codex.p15 import identity
from cloud.codex.p15b.common import PATH, receive, send
from cloud.codex.p17.authority import Witness, _isolated
from evaluation.development.flash.construction.trial.ledger import require

from .journal import ROOT, Journal, initialize
from .live import signer

STEPS = ("intent", "signed", "copied", "confirmed")
ACTIONS = ("start", "claim", "begin", "dispatch", "receipt", "decision", "close")
EXIT = 76


def forward(anchor, packet):
    with socket.socket(socket.AF_UNIX) as stream:
        stream.settimeout(9)
        stream.connect(str(anchor.root / "control"))
        with stream.makefile("rwb") as pipe:
            send(packet, pipe)
            return receive(pipe)


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(10)
        try:
            packet = receive(self.rfile)
            reply = self.server.journal.handle(packet, forward, self.interrupt)
        except Exception:
            reply = {"error": "REFUSED"}
        send(reply, self.wfile)

    def interrupt(self, event, step):
        if (event["action"], step) == self.server.cut:
            os._exit(EXIT)


class _Server(socketserver.UnixStreamServer):
    def handle_error(self, request, client_address):
        # Never log packet data, exception text or filesystem details.
        return


@contextmanager
def service_lock(folder):
    identity.check(folder, directory=True)
    fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def serve(descriptor):
    _isolated()
    root = Path(descriptor["root"])
    anchor = Witness(Path(descriptor["vault"]), descriptor["public"])
    cut = tuple(descriptor["cut"])
    require(not cut or cut in {(a, s) for a in ACTIONS for s in STEPS}, "Bad cut")
    with service_lock(anchor.root / "confirmed"), service_lock(root / "records"):
        journal = Journal(root, anchor)
        control = root / "control"
        if os.path.lexists(control):
            info = control.lstat()
            require(
                stat.S_ISSOCK(info.st_mode)
                and info.st_uid == os.getuid()
                and info.st_nlink == 1,
                "Unexpected control",
            )
            control.unlink()
        with _Server(str(control), _Handler) as server:
            server.journal = journal
            server.cut = cut
            send({"ready": True, "repaired": journal.repaired})
            server.serve_forever()


@dataclass(frozen=True)
class Client(Witness):
    authority_path: Path

    @contextmanager
    def exclusive(self):
        # The lock covering an actual send outlives any broker replacement.
        with Witness(self.authority_path, self.public).exclusive(), super().exclusive():
            yield


class Broker:
    def __init__(self, root, anchor):
        self.anchor = anchor
        self.client = Client(root, anchor.public, anchor.root)
        self.proc = None
        self.repaired = False
        self.restarts = 0

    def start(self, cut=()):
        require(self.proc is None, "Broker already running")
        _isolated()
        process = subprocess.Popen(
            [sys.executable, "-Bm", "cloud.codex.p18.broker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"PATH": PATH, "HOME": "/tmp", "LANG": "C.UTF-8"},
        )
        try:
            send(
                dict(
                    root=str(self.client.root),
                    vault=str(self.anchor.root),
                    public=self.anchor.public,
                    cut=cut,
                ),
                process.stdin,
            )
            process.stdin.close()
            require(select.select([process.stdout], [], [], 30)[0], "No broker response")
            reply = receive(process.stdout)
            require(
                reply.get("ready") is True and type(reply.get("repaired")) is bool,
                "Replica unavailable",
            )
            self.repaired = reply["repaired"]
            self.proc = process
        except BaseException:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=10)
            raise
        finally:
            process.stdin.close()
            process.stdout.close()

    def stop(self):
        process = self.proc
        if process is not None:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=10)
            self.proc = None

    def restart(self, cut=()):
        self.stop()
        self.start(cut)
        self.restarts += 1

    def audit(self):
        # A verifier replays both signed copies, even for an apparently clean shutdown.
        with self.client.exclusive():
            verified = Journal(self.client.root, self.anchor, audit_only=True)
            require(verified.tip == self.client.current(), "Mismatched terminal")
            first = self.client.audit()
            second = self.anchor.audit()
            require(
                first == second and self.client.current() == self.anchor.current(),
                "Independent audit failed",
            )
            return first


@contextmanager
def running():
    _isolated()
    with ExitStack() as stack:
        live = stack.enter_context(signer())
        tmp = stack.enter_context(tempfile.TemporaryDirectory(dir=ROOT, prefix="replica-"))
        root = Path(tmp)
        initialize(root, live)
        broker = Broker(root, live)
        stack.callback(broker.stop)
        broker.start()
        yield broker


if __name__ == "__main__":
    os.umask(0o077)
    try:
        serve(receive())
    except Exception:
        send({"ready": False})
        raise SystemExit(1) from None
