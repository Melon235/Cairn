"""Synthetic memory transfer over an already-authenticated, private duplex pipe.

No listener, remote command, address or credential input. Neither this code
nor its transcript can vouch for the physical placement of the two endpoints.
"""

import os
import signal
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from cloud.codex.p15b.common import PATH, receive, send
from cloud.codex.p20.recovery import artifacts

from . import deploy, transfer
from .core import HERE, digest, disconnected, exact, file, isolated_main, load, need, save, sha

REMOTE = "p21-offline-pipe-1"
DEST = Path("/peer/record.json")


def policy():
    return digest(
        [REMOTE, transfer.contract(), sha(file(HERE / "peer.py")), sha(file(HERE / "peer.sh"))]
    )


def pipes(left, right):
    a, b = (os.fstat(s.fileno()) for s in (left, right))
    for p in [a, b]:
        need(stat.S_ISFIFO(p.st_mode) or stat.S_ISSOCK(p.st_mode), "PIPE_ONLY")
    need(not os.path.samestat(a, b), "CROSSED_PIPE")


def receiver():
    pipes(sys.stdin, sys.stdout)
    send([REMOTE, policy()])
    exact(receive(), "START")
    # Unshared endpoint gets no input or output volume. The handshake above
    # terminates before any more bytes are sent on stdin.
    cmd = deploy.command("destination")
    os.execve(cmd[0], cmd, {"PATH": PATH})


def perform(remote, code):
    exact(remote.read(), [REMOTE, policy()])
    remote.send("START")
    with deploy.isolated("origin") as local:
        pair = transfer.pairing(local.read(), remote.read(), code)
        local.send(pair)
        remote.send(pair)
        offer = local.read()
        remote.send(offer)
        deploy.relay(local, remote)
        challenge = remote.read()
        local.send(challenge)
        permit = local.read()
        closed = local.read()
        local.end()
    exact(closed["closed"], "origin")
    remote.send(permit)
    result = remote.read()
    finished = remote.read()
    exact(finished["closed"], "destination")
    proof = dict(
        pair=pair,
        contract=code,
        chain=[offer, challenge, permit, result],
        refusals=dict(origin=closed["refusals"], destination=finished["refusals"]),
        physical=False,
        sent=0,
    )
    transfer.audit(proof, code)
    return proof


def sender():
    pipes(sys.stdin, sys.stdout)
    need(not DEST.exists(), "PRESERVE")
    # Reads are from the remote's stdout. Writes go to its stdin.
    remote = deploy.Channel(SimpleNamespace(stdout=sys.stdin.buffer, stdin=sys.stdout.buffer))
    signature = policy()
    proof = perform(remote, transfer.contract())
    need(not sys.stdin.buffer.read(1), "TRAILING_FRAME")
    exact(policy(), signature)
    save(DEST, dict(policy=signature, proof=proof))


def trial():
    # Exercise the two command entry points through different anonymous pipes.
    here = [sys.executable, "-B", "-m", "cloud.codex.p21.peer"]
    with subprocess.Popen(
        [*here, "receiver"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    ) as b:
        try:
            with subprocess.Popen(
                [*here, "sender"],
                stdin=b.stdout,
                stdout=b.stdin,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            ) as a:
                b.stdin.close()
                b.stdout.close()
                try:
                    exact(b.wait(timeout=1800), 0, "RECEIVER_EXIT")
                    exact(a.wait(timeout=120), 0, "SENDER_EXIT")
                finally:
                    if a.poll() is None:
                        a.kill()
        finally:
            if b.poll() is None:
                b.kill()


def verify(result):
    exact(sorted(result), ["policy", "proof"])
    exact(result["policy"], policy())
    return transfer.audit(result["proof"], transfer.contract())


def main():
    signal.alarm(2000)
    (mode,) = sys.argv[1:]
    disconnected()
    artifacts.validate()
    if mode == "selftest":
        trial()
    else:
        exact(mode, "audit")
    proof = load(DEST, private=True)
    receipt = verify(proof)
    if mode == "audit":
        exact(proof, load(HERE / "pipe.json"))
    print("PIPE_OK", receipt, flush=True)
    print("CLEAN", flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] in (["sender"], ["receiver"]):
        # stdout is exclusively protocol, including in all failure paths.
        try:
            signal.alarm(1800)
            disconnected()
            artifacts.validate()
            (sender if sys.argv[1] == "sender" else receiver)()
        except Exception:
            raise SystemExit(1) from None
    else:
        isolated_main(main)
