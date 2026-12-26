"""Single non-resumable start. No Git writes during registration or verification."""

import fcntl
import json
import os
import re
import secrets
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from evaluation.development.flash.construction.trial.base import digest, encode, sha
from evaluation.development.flash.construction.trial.ledger import require

from . import identity
from .identity import check, exclusive, pristine, sync

REF = "refs/heads/codex/cairn-p1"
ORIGIN = "https://github.com/Melon235/Cairn.git"
MARKER = "cloud/codex/p15/STARTED.json"
REGISTRATION = "cloud/codex/p15/registration.json"


def git(*args, data=None, index=None):
    env = {
        k: v
        for k, v in os.environ.items()
        if k in ("HOME", "PATH", "LANG", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY")
    }
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1")
    if index is not None:
        env["GIT_INDEX_FILE"] = index
    return (
        subprocess.check_output(
            ["git", *args], input=data, env=env, stderr=subprocess.DEVNULL, timeout=45
        )
        .decode()
        .strip()
    )


def remote():
    answer = git("ls-remote", "--exit-code", "origin", REF)
    head, ref = answer.split()
    require(ref == REF and re.fullmatch("[0-9a-f]{40}", head), "Wrong remote")
    return head


def _publish(parent, marker):
    """A sibling commit cannot fast-forward a competing start. Never retry a push."""
    require(remote() == parent == git("rev-parse", "HEAD"), "Stale head")
    require(not git("ls-tree", parent, "--", MARKER), "Already claimed")
    with tempfile.TemporaryDirectory() as tmp:
        index = str(Path(tmp) / "index")
        git("read-tree", parent, index=index)
        blob = git("hash-object", "-w", "--stdin", data=(encode(marker) + "\n").encode())
        git("update-index", "--add", "--cacheinfo", f"100644,{blob},{MARKER}", index=index)
        tree = git("write-tree", index=index)
        commit = git("commit-tree", tree, "-p", parent, "-m", "P1.5: consume single launch")
    require(git("diff", "--name-only", parent, commit) == MARKER, "Unrelated change")
    git("push", "--no-follow-tags", "origin", f"{commit}:{REF}")
    require(remote() == commit, "Unconfirmed launch, freeze")
    return commit


def signed(payload, key):
    return {"payload": payload, "signature": key.sign(encode(payload).encode()).hex()}


def verify(record, public, expected):
    require(set(record) == {"signature", "payload"}, "Bad envelope")
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(public)).verify(
        bytes.fromhex(record["signature"]), encode(expected).encode()
    )
    require(encode(record["payload"]) == encode(expected), "Wrong signed material")


@contextmanager
def consume(parent, permit):
    """No signing of launch permissions here, and no resume operation."""
    from evaluation.development.flash.construction.trial.protocol import ROOT, SEALED

    from .registration import verify_cloud

    require(
        not {
            "DEEPSEEK_API_KEY",
            "DEEPSEEK_BASE_URL",
            "CAIRN_DSN",
            "NODE_OPTIONS",
            "DSH_HOME",
            "YARD_SPEC",
            "CAIRN_REQUEST_SPEC",
            "CAIRN_SYNTHETIC_SPEC",
            "GITHUB_ACTIONS",
        }
        & os.environ.keys(),
        "Untrusted coordinator environment",
    )
    require(Path.cwd() == ROOT and not SEALED.exists(), "Wrong checkout or sealed results")
    registration = verify_cloud()
    key, descriptor = identity.local()
    require(descriptor == registration["identity"], "Wrong machine or identity")
    with _consume(identity.ROOT, parent, registration, permit, key) as batch:
        yield batch


@contextmanager
def _consume(root, parent, registration, permit, key):
    """One process for the entire batch. A crash, reboot or ambiguous push burns the start."""
    check(root, directory=True)
    check(root / "lock")
    with (root / "lock").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pristine(root)
        require(re.fullmatch("[0-9a-f]{40}", parent), "Invalid commit")
        fingerprint = digest(registration)
        public = registration["identity"]["public"]
        require(key.public_key().public_bytes_raw().hex() == public, "Wrong signer")
        verify(
            permit, public, dict(purpose="start-once", registration=fingerprint, head=parent)
        )
        require(
            git("remote", "get-url", "--all", "origin") == ORIGIN
            and git("remote", "get-url", "--push", "--all", "origin") == ORIGIN,
            "Wrong destination",
        )
        require(git("rev-parse", "--is-shallow-repository") == "false", "Incomplete history")
        require(
            not git("log", "--full-history", "-1", "--format=%H", parent, "--", MARKER),
            "Prior start",
        )
        require(
            git("symbolic-ref", "HEAD") == REF and not git("status", "--porcelain"), "Dirty"
        )
        require(
            encode(json.loads(git("show", f"{parent}:{REGISTRATION}"))) == encode(registration),
            "Drift",
        )
        require(remote() == parent == git("rev-parse", "HEAD"), "Stale head")
        token = secrets.token_bytes(32)
        statement = dict(parent=parent, registration=fingerprint, instance=sha(token))
        exclusive(root / "started", encode(statement).encode())
        commit = _publish(parent, signed(statement, key))
        # Only the winning live process reaches this point. No resume from a file.
        batch = root / "batch"
        batch.mkdir(mode=0o700)
        sync(root)
        exclusive(batch / "confirmed", commit.encode())
        yield batch
