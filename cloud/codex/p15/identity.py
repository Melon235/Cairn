"""Private state is never mounted into a dsh process or included in Git."""

import os
import secrets
import stat
from hashlib import sha256
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path("/workspace/.cairn-p15-private")


def check(path, *, directory=False):
    s = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (
        path.resolve() != path
        or not kind(s.st_mode)
        or s.st_uid != os.getuid()
        or stat.S_IMODE(s.st_mode) != (0o700 if directory else 0o600)
        or (not directory and s.st_nlink != 1)
    ):
        raise PermissionError("Unsafe private state")


def exclusive(path, data):
    check(path.parent, directory=True)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    sync(path.parent)
    check(path)


def sync(path):
    folder = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def boot():
    return sha256(Path("/proc/sys/kernel/random/boot_id").read_bytes()).digest()


def initialize():
    os.umask(0o077)
    ROOT.mkdir(mode=0o700, exist_ok=False)
    exclusive(ROOT / "boot", boot())
    exclusive(ROOT / "instance", secrets.token_bytes(32))
    exclusive(ROOT / "identity", Ed25519PrivateKey.generate().private_bytes_raw())
    exclusive(ROOT / "lock", b"")
    (ROOT / "reports").mkdir(mode=0o700)
    sync(ROOT)
    sync(ROOT.parent)
    print("New private identity created. No leases or launch authority.")


def local():
    check(ROOT, directory=True)
    for filename in ("identity", "boot", "instance", "lock"):
        check(ROOT / filename)
    if boot() != (ROOT / "boot").read_bytes():
        raise PermissionError("Boot changed. Freeze and reconcile.")
    key = Ed25519PrivateKey.from_private_bytes((ROOT / "identity").read_bytes())
    location = sha256(str(ROOT).encode() + (ROOT / "instance").read_bytes()).hexdigest()
    return key, {"public": key.public_key().public_bytes_raw().hex(), "instance": location}


def pristine(root):
    check(root, directory=True)
    check(root / "reports", directory=True)
    require_empty = {"reports", "boot", "instance", "identity", "lock"}
    if {p.name for p in root.iterdir()} != require_empty:
        raise PermissionError("Prior or unknown private state. Freeze and reconcile.")


if __name__ == "__main__":
    if any(
        Path(__file__).with_name(name).exists()
        for name in ("registration.json", "preflight.json", "STARTED.json")
    ):
        raise PermissionError("Registration exists. Never regenerate this identity.")
    initialize()
