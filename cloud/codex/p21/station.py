"""One endpoint of the disposable lab. stdin/stdout carry only private IPC."""

import os
import secrets
import sys
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloud.codex.p15b.common import receive, send
from cloud.codex.p20.recovery import artifacts, memory
from cloud.codex.p20.recovery.lab import rejects
from cloud.codex.p20.recovery.virtual import Guest, create

from . import installer
from . import transfer as t
from .core import Stop, digest, disconnected, exact, file, need, put, sha


def boot_hash(peers, guest):
    return digest([t.DOMAIN, peers, guest.role, guest.boot])


def connect(role, current, key):
    ours = t.hello(role, current, key)
    send(ours)
    pair = receive()
    exact(pair, t.pairing(pair["origin"], pair["destination"], current))
    exact(pair[role], ours)
    return pair


def collect(machine):
    with redirect_stdout(sys.stderr):
        trace, n = memory.collect(machine)
    exact(n, 2)
    return trace


def origin(root, directory, ram, peers, key):
    disk = create(directory / "local", 64)
    machine = Guest(root, ram, disk, "origin")
    trace = collect(machine)
    blob = file(disk, private=True, limit=t.SIZE)
    exact(len(blob), t.SIZE)
    snapshot = t.offer(boot_hash(peers, machine), sha(blob), trace)
    row = t.issue(key, peers, [], "offer", snapshot)
    send(row)
    # Fixed length, never serialized as JSON or sent to a log.
    exact(receive(), "STREAM")
    sys.stdout.buffer.write(blob)
    sys.stdout.buffer.flush()
    chain = [row]
    receipt = receive()
    accepted = t.ready(snapshot, receipt["payload"]["evidence"]["target"])
    with rejects("", InvalidSignature):
        t.confirm("ready", chain, peers, receipt, t.ready(snapshot, secrets.token_hex(32)))
    with rejects("SAME_BOOT", Stop):
        t.ready(snapshot, snapshot["source"])
    t.confirm("ready", chain, peers, receipt, accepted)
    permit = t.issue(key, peers, [row, receipt], "release", t.release(snapshot, accepted))
    t.consume(directory, "release", permit)
    with rejects("", FileExistsError):
        t.consume(directory, "release", permit)
    send(permit)


def destination(root, directory, ram, peers, key):
    row = receive()
    data = row["payload"]["evidence"]
    snapshot = t.offer(data["source"], data["disk"], data["trace"])
    fake = dict(peers, origin=dict(peers["origin"], key=peers["destination"]["key"]))
    with rejects("", InvalidSignature):
        t.confirm("offer", [], fake, row, snapshot)
    t.confirm("offer", [], peers, row, snapshot)
    send("ACCEPT_STREAM")
    blob = sys.stdin.buffer.read(t.SIZE)
    exact(len(blob), t.SIZE)
    modified = sha(bytes([blob[0] ^ 1]) + blob[1:])
    with rejects("", InvalidSignature):
        t.confirm("offer", [], peers, row, dict(snapshot, disk=modified))
    with rejects("", InvalidSignature):
        old = dict(peers, destination=dict(peers["destination"], version=secrets.token_hex(32)))
        t.confirm("offer", [], old, row, snapshot)
    t.confirm("offer", [], peers, row, dict(snapshot, disk=sha(blob)))
    disk = directory / "restored"
    put(disk, blob)
    del blob
    guest = Guest(root, ram, disk, "destination")
    try:
        target = boot_hash(peers, guest)
        accepted = t.ready(snapshot, target)
        receipt = t.issue(key, peers, [row], "ready", accepted)
        send(receipt)
        permit = receive()
        chain = [row, receipt]
        with rejects("", InvalidSignature):
            wrong = t.release(snapshot, t.ready(snapshot, secrets.token_hex(32)))
            t.confirm("release", chain, peers, permit, wrong)
        valid = t.release(snapshot, accepted)
        t.confirm("release", chain, peers, permit, valid)
        exact(artifacts.content(disk), snapshot["disk"])
        t.consume(directory, "apply", permit)
        with rejects("", FileExistsError):
            t.consume(directory, "apply", permit)
        guest.send("APPLY", guest.boot)
        after = collect(guest)
    finally:
        guest.crash()
    exact(after, snapshot["trace"])
    exact(artifacts.content(disk), snapshot["disk"])
    send(t.issue(key, peers, chain + [permit], "restored", t.restored(valid, after)))


def station(role):
    disconnected()
    need(role in t.ROLES)
    need(not Path("/out").exists() and not Path("/var/run/docker.sock").exists())
    artifacts.validate()
    current = t.contract()
    root = artifacts.BASE / "linux"
    with TemporaryDirectory(dir="/tmp") as out:
        directory = Path(out)
        with redirect_stdout(sys.stderr):
            ram, pins = memory.build_guest(root, directory, 1)
        exact(list(pins), [current["build"][k] for k in ("wheel", "environment", "image")])
        exact(artifacts.files(Path("/tmp/finished-1/venv"))["entries"], 1461)
        key = Ed25519PrivateKey.generate()
        peers = connect(role, current, key)
        function = origin if role == "origin" else destination
        function(root, directory, ram, peers, key)
        exact(artifacts.content(ram), current["build"]["image"])
        exact(artifacts.files(Path("/tmp/finished-1/venv"))["sha256"], pins[1])
        exact(t.contract(), current)
        artifacts.validate()
    send(dict(closed=role, refusals=t.REFUSALS[role]))


if __name__ == "__main__":
    os.umask(0o077)
    try:
        (role,) = sys.argv[1:]
        station(role)
    except Exception as exc:
        installer.stopped(exc)
        raise SystemExit(1) from None
