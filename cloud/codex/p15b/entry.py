"""Single credential holder. No daemon, launch-on-setup or provider overrides."""

import ctypes
import os
import resource
import socket
import subprocess
import sys
from pathlib import Path


def protect():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if ctypes.CDLL(None).prctl(4, 0, 0, 0, 0) != 0:
        raise PermissionError("Non-dumpable holder required")


def main():
    protect()
    token = os.environ.pop("DEEPSEEK_API_KEY", None)
    os.umask(0o077)
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from cloud.codex.p15 import identity
    from cloud.codex.p15b import admission, batch, provider, registry
    from cloud.codex.p15b.attest import once, status
    from cloud.codex.p15b.common import clean, read, receive, send
    from cloud.codex.p15b.recount import recount_bundle
    from evaluation.development.flash.construction.trial.base import digest
    from evaluation.development.flash.construction.trial.ledger import require

    mode, *args = sys.argv[1:]
    if mode in ("--regrade", "--recount"):
        require(len(args) == 1 and not token, "Archive only")
        summary = recount_bundle(
            read(Path(args[0]).resolve()),
            registry.verify(public_only=True),
            mode == "--regrade",
        )
        batch.progress(
            "VERIFIED",
            positions=summary["accounting"]["positions"],
            upper_nusd=summary["accounting"]["upper_nusd"],
        )
        return
    if mode == "--status":
        require(not args and not token, "Read-only")
        batch.progress("STATUS", **status.status(identity.ROOT))
        return
    record = registry.verify()
    if mode == "--verify":
        require(not args and not token, "Verification only")
        identity.pristine(identity.ROOT)
        _, key = registry.signing()
        require(
            key.public_key().public_bytes_raw().hex() == record["identity"]["public"], "Signer"
        )
        batch.progress("VERIFIED", registration=digest(record))
        return
    require(
        mode in ("--execute", "--signer") and len(args) == (2 if mode == "--execute" else 3),
        "Expected parent and registration",
    )
    parent, expected = args[:2]
    require(expected == digest(record), "Registration mismatch")
    identity.pristine(identity.ROOT)
    receipt = once.verify()
    admission.check_head(parent, record)
    if mode == "--signer":
        require(token is None, "Provider binding in signer")
        with socket.socket(fileno=int(args[2])) as pipe, pipe.makefile("rwb") as stream:
            require(
                receive(stream) == dict(head=parent, registration=expected, coverage=receipt),
                "Not armed",
            )
            _, key = registry.signing()
            require(
                key.public_key().public_bytes_raw().hex() == record["identity"]["public"],
                "Signer",
            )
            bundle = batch.run(stream, identity.ROOT, parent, record, key)
        summary = recount_bundle(bundle, record, True)
        from cloud.codex.p15b.common import save

        save(identity.ROOT / "batch" / "summary.json", summary)
        batch.progress(
            "COMPLETE",
            positions=summary["accounting"]["positions"],
            upper_nusd=summary["accounting"]["upper_nusd"],
        )
        return
    require(bool(token), "Missing runtime binding")
    outer, inner = socket.socketpair()
    with outer, inner, outer.makefile("rwb") as stream:
        cmd = [
            sys.executable,
            "-IB",
            __file__,
            "--signer",
            parent,
            expected,
            str(inner.fileno()),
        ]
        with subprocess.Popen(
            cmd,
            pass_fds=(inner.fileno(),),
            env=clean(),
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as signer:
            inner.close()
            try:
                send(dict(head=parent, registration=expected, coverage=receipt), stream)
                provider.serve(stream, token, parent, record)
                require(signer.wait() == 0, "Reconciliation stopped")
            finally:
                if signer.poll() is None:
                    outer.shutdown(socket.SHUT_RDWR)
                    try:
                        signer.wait(timeout=60)
                    except subprocess.TimeoutExpired:
                        signer.kill()


if __name__ == "__main__":
    try:
        main()
    except BaseException as exc:
        print("FROZEN", type(exc).__name__, flush=True)
        sys.exit(1)
