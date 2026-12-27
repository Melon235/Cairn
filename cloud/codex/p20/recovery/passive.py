"""A local byte sink. Every arrival is counted, including identical bytes."""

import hashlib
import os
import re
import select
import subprocess
import sys
from pathlib import Path

FRAME = rb"[0-9a-f]{64}\n"


def observe():
    # The observer has no fixture, ledger, expected count or duplicate filter.
    for i, line in enumerate(sys.stdin.buffer, 1):
        if not re.fullmatch(FRAME, line) or i > 4096:
            return 1
        with os.fdopen(int(sys.argv[1]), "ab", closefd=False) as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
        print(i, hashlib.sha256(line).hexdigest(), flush=True)
    return 0


class Passive:
    def __init__(self, path):
        self.path = path
        self.arrived = 0
        self.expected = []

    def __enter__(self):
        with self.path.open("xb") as output:
            os.fchmod(output.fileno(), 0o600)
            self.p = subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-S",
                    Path(__file__).resolve(),
                    str(output.fileno()),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                pass_fds=(output.fileno(),),
                bufsize=0,
                env={},
            )
        return self

    def receive(self, token):
        data = (token + "\n").encode("ascii")
        if not re.fullmatch(FRAME, data) or self.p.stdin.write(data) != len(data):
            raise ValueError("Invalid transmission")
        if not select.select([self.p.stdout], [], [], 30)[0]:
            raise ValueError("Observer deadline")
        self.arrived += 1
        expected = f"{self.arrived} {hashlib.sha256(data).hexdigest()}\n".encode()
        if self.p.stdout.readline(100) != expected:
            raise ValueError("No observer acknowledgment")

    def check(self):
        ids = self.path.read_text("ascii").splitlines()
        if len(ids) != len(set(ids)) or len(ids) != self.arrived or ids != self.expected:
            raise ValueError("Unexpected, missing or repeated arrival")
        return self.arrived

    def __exit__(self, kind, *args):
        try:
            self.p.communicate(timeout=10)
            if kind is None:
                if self.p.returncode != 0:
                    raise ValueError("Observer unavailable")
                self.check()
        finally:
            if self.p.poll() is None:
                self.p.kill()
                self.p.communicate()


if __name__ == "__main__":
    sys.exit(observe())
