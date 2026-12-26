"""No restart after an attempted publication. A permit never leaves process memory."""

import fcntl
import json
import re
import secrets
from contextlib import contextmanager

from cloud.codex.p15 import claim, identity
from evaluation.development.flash.construction.trial.base import digest, encode, sha
from evaluation.development.flash.construction.trial.ledger import require

from .common import save

ORIGIN = claim.ORIGIN
FILE = "cloud/codex/p15b/registration.json"


def check_head(parent, record):
    git = claim.git
    require(
        re.fullmatch("[0-9a-f]{40}", parent)
        and git("symbolic-ref", "HEAD") == claim.REF
        and git("rev-parse", "--is-shallow-repository") == "false"
        and git("remote", "get-url", "--all", "origin") == ORIGIN
        and git("remote", "get-url", "--push", "--all", "origin") == ORIGIN
        and git("rev-parse", "HEAD") == parent == claim.remote()
        and not git("status", "--porcelain")
        and not git("log", "--full-history", "-1", "--format=%H", parent, "--", claim.MARKER)
        and encode(json.loads(git("show", f"{parent}:{FILE}"))) == encode(record),
        "Unexpected remote, marker, history or registration",
    )


@contextmanager
def start(root, parent, record, key):
    identity.check(root, directory=True)
    identity.check(root / "lock")
    with (root / "lock").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        identity.pristine(root)
        check_head(parent, record)
        approval = dict(purpose="start-once", head=parent, registration=digest(record))
        permit = claim.signed(approval, key)
        claim.verify(permit, record["identity"]["public"], approval)
        statement = dict(
            parent=parent, registration=digest(record), instance=sha(secrets.token_bytes(32))
        )
        save(root / "started", statement)
        marker = claim.signed(statement, key)
        commit = claim._publish(parent, marker)
        batch = root / "batch"
        batch.mkdir(mode=0o700)
        identity.sync(root)
        save(batch / "confirmed", dict(commit=commit, marker=marker))
        yield batch, commit
