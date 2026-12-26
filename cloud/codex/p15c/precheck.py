"""Outer PID and filesystem view. No process arguments, names or paths in output."""

import os
import subprocess
from pathlib import Path

FORMAL = Path("/workspace/.cairn-p15-private")
INDICATORS = {
    "authorized.sha",
    "admitted.json",
    "yard-signing.bin",
    "STARTED.json",
    "started",
    "consumed",
    "permit",
    "leases",
    "receipts.json",
    "activation",
    "confirmed",
    "balance-03b.json",
    "balance-03c.json",
}


def busy():
    for p in Path("/proc").glob("[0-9]*"):
        if int(p.name) in (os.getpid(), os.getppid()):
            continue
        try:
            if p.stat().st_uid != os.getuid():
                continue
            args = (p / "cmdline").read_bytes().split(b"\0")
        except (FileNotFoundError, ProcessLookupError):
            continue
        if any(
            a.endswith((b"/dsh", b"/dsh.mjs", b"/trial/runner.py"))
            or (
                len(a) < 300
                and any(
                    k in a
                    for k in (
                        b"codex/p15",
                        b"codex.p15",
                        b"construction.trial.runner",
                    )
                )
            )
            for a in args
        ):
            return True
    return bool(
        subprocess.check_output(
            [
                "/usr/local/bin/docker",
                "--host=unix:///var/run/docker.sock",
                "ps",
                "-aq",
                "--filter",
                "label=org.cairn.test",
            ],
            env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp"},
            stderr=subprocess.DEVNULL,
            timeout=30,
        ).strip()
    )


def elsewhere():
    def error(exc):
        raise exc

    for base in ("/workspace", "/tmp", Path.home()):
        for folder, dirs, files in os.walk(base, onerror=error):
            path = Path(folder)
            if path == FORMAL:
                # The inner verifier handles the entire private directory under lock.
                dirs.clear()
                continue
            if (
                "identity" in files
                and ("instance" in files or "boot" in files)
                or INDICATORS.intersection(dirs)
                or INDICATORS.intersection(files)
                or any(f.endswith((".attempt", ".hold")) for f in files)
            ):
                return True
    return False


if __name__ == "__main__":
    try:
        if busy() or elsewhere():
            raise PermissionError
    except Exception as exc:
        print("FROZEN outer inventory", type(exc).__name__)
        raise SystemExit(1) from None
