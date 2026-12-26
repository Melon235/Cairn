"""Keep the existing credential holder / private signer / isolated worker split."""

import os
import socket
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from cloud.codex.p15 import claim, identity, registration  # noqa: E402
from cloud.codex.p15b import batch, isolate, provider  # noqa: E402
from cloud.codex.p15b.attest import status  # noqa: E402
from cloud.codex.p15b.common import clean, receive, save, send  # noqa: E402
from cloud.codex.p15b.entry import protect  # noqa: E402
from cloud.codex.p15b.recount import recount_bundle  # noqa: E402
from cloud.codex.p15c import guard, inventory, proof  # noqa: E402
from evaluation.development.flash.construction.trial.base import digest  # noqa: E402
from evaluation.development.flash.construction.trial.ledger import require  # noqa: E402


def inspect():
    """Read-only, except for the isolated, disposable coordinator probe."""
    root = identity.ROOT
    with inventory.controller(root), inventory.exclusive(root):
        files = sorted((proof.HERE / "chain").glob("*.json"))
        require(
            files and len(files) == len(list(files[0].parent.iterdir())), "Incomplete chain"
        )
        expected = digest(registration.read(files[-1]))
        covered = (root / "reports" / inventory.ATTEMPT).exists()
        head = claim.git("rev-parse", "HEAD")
        review = claim.git("rev-parse", head + "^") if covered else head
        _, record, _, _ = guard.verify(review, expected, covered)
        with isolate.coordinator():
            batch.progress("READY")
        require(claim.remote() == head, "Review changed")
        batch.progress(
            "VERIFIED",
            review=review,
            certificate=expected,
            registration=digest(proof.registration(record)),
        )


def signer(review, expected, fd):
    root = identity.ROOT
    with inventory.exclusive(root):
        head, record, (_, key), receipt = guard.verify(review, expected, True)
    with socket.socket(fileno=int(fd)) as pipe, pipe.makefile("rwb") as stream:
        require(
            receive(stream) == dict(head=head, continuity=expected, coverage=receipt),
            "No authorization from holder",
        )
        bundle = batch.run(stream, root, head, record, key)
    summary = recount_bundle(bundle, record, True)
    save(root / "batch" / "summary.json", summary)
    batch.progress(
        "COMPLETE",
        positions=summary["accounting"]["positions"],
        upper_nusd=summary["accounting"]["upper_nusd"],
    )


def execute(review, expected, token):
    root = identity.ROOT
    with inventory.controller(root):
        with inventory.exclusive(root):
            head, record, _, receipt = guard.verify(review, expected, True)
        outer, inner = socket.socketpair()
        with outer, inner, outer.makefile("rwb") as stream:
            cmd = [
                sys.executable,
                "-IB",
                __file__,
                "--signer",
                review,
                expected,
                str(inner.fileno()),
            ]
            with subprocess.Popen(
                cmd,
                pass_fds=(inner.fileno(),),
                env=clean(),
                stdin=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ) as child:
                inner.close()
                try:
                    send(dict(head=head, continuity=expected, coverage=receipt), stream)
                    provider.serve(stream, token, head, record)
                    require(child.wait() == 0, "Reconciliation stopped")
                finally:
                    if child.poll() is None:
                        try:
                            outer.shutdown(socket.SHUT_RDWR)
                        except OSError:
                            pass
                        try:
                            child.wait(timeout=60)
                        except subprocess.TimeoutExpired:
                            child.kill()


def main():
    protect()
    os.umask(0o077)
    require("GITHUB_ACTIONS" not in os.environ, "Manual only")
    mode, *args = sys.argv[1:]
    if mode in ("--approved-once", "--approved-execute"):
        token = os.environ.pop("DEEPSEEK_API_KEY", None)
        require(token and len(args) == 2, "Explicit approval and binding required")
        if mode == "--approved-once":
            guard.account_once(*args, token)
            batch.progress("COVERAGE_VERIFIED")
        else:
            execute(*args, token)
        return
    require("DEEPSEEK_API_KEY" not in os.environ, "Credential in offline process")
    if mode == "--signer" and len(args) == 3:
        signer(*args)
    elif mode == "--status" and not args:
        batch.progress("STATUS", **status.status(identity.ROOT))
    elif mode == "--verify" and not args:
        inspect()
    elif mode == "--certify" and len(args) == 1:
        batch.progress("OFFLINE_ONLY", certificate=guard.certify(*args))
    else:
        raise PermissionError("Unsupported invocation")


if __name__ == "__main__":
    try:
        main()
    except BaseException as exc:
        print("FROZEN", type(exc).__name__, flush=True)
        sys.exit(1)
