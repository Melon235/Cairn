"""Common storage and fail-closed evidence rules for the disconnected rehearsal."""

import os
import re
import sys
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from cloud.codex.p21.core import HASH, ROOT, Stop, digest, exact, file, need, raw, sha

from .plan import DOMAIN

HERE = Path(__file__).resolve().parent
BASE = Path("/workspace/cairn-progress/P23")
OUT = Path("/out")
VAULT = Path("/vault")


def fingerprint(paths):
    return digest({p: sha(file(HERE / p)) for p in paths})


def inputs():
    """Pin dependencies reused directly, including validation and isolation code."""
    folders = [
        ROOT / p
        for p in (
            "cloud/codex/p15b",
            "cloud/codex/p20/recovery",
            "cloud/codex/p21",
            "cloud/codex/p22",
            "src/cairn",
            "src/cairn_continuity",
            "integrations/dsh/first_contact",
        )
    ]
    paths = {
        f
        for base in folders
        for f in base.rglob("*")
        if f.suffix in (".py", ".sql", ".mjs", ".sh")
    }
    paths.update(
        ROOT / k
        for k in (
            "pyproject.toml",
            "uv.lock",
            "tests/integration/p20_client.py",
            "tests/integration/p20_blind.py",
        )
    )
    return digest({str(p.relative_to(ROOT)): sha(file(p)) for p in paths})


def keypair():
    key = Ed25519PrivateKey.generate()
    return key, key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()


def signature(key, purpose, data):
    # There is no key file or shared signing service in this exercise.
    return key.sign(raw([DOMAIN, purpose, data])).hex()


def verify(public, purpose, data, sig):
    need(isinstance(public, str) and HASH.fullmatch(public), "PUBLIC")
    need(isinstance(sig, str) and re.fullmatch("[0-9a-f]{128}", sig), "SIGNATURE")
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(public)).verify(
        bytes.fromhex(sig), raw([DOMAIN, purpose, data])
    )


def attested(purpose, data):
    key, public = keypair()
    return dict(public=public, signature=signature(key, purpose, data), payload=data)


def attest(purpose, note):
    exact(sorted(note), ["payload", "public", "signature"])
    verify(note["public"], purpose, note["payload"], note["signature"])
    return note["payload"]


def hashes(obj):
    return {path: sha(value.encode()) for path, value in obj.items()}


def frames(exc):
    result = []
    t = exc.__traceback__
    while t is not None:
        path = Path(t.tb_frame.f_code.co_filename)
        if (
            path.is_relative_to(ROOT)
            and path.suffix == ".py"
            and re.fullmatch(r"[a-zA-Z_0-9]+", path.stem)
        ):
            result.append(f"{path.parent.name}/{path.stem}-{t.tb_lineno}")
        t = t.tb_next
    return result[-8:]


def run(fn):
    os.umask(0o077)
    try:
        fn()
    except Exception as e:
        tag = (
            str(e)
            if isinstance(e, Stop) and re.fullmatch("[A-Z0-9_]{1,45}", str(e))
            else type(e).__name__
        )
        print("STOP", tag, *frames(e), file=sys.stderr, flush=True)
        raise SystemExit(1) from None
