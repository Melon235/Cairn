"""Offline pair protocol. The supervisor pins both endpoints on separate pipes.

Every assertion covers the session, both keys, the two installations and the
previous message. The messages are commitments only, never restore material.
"""

import re
import secrets

from cloud.codex.p15 import claim
from cloud.codex.p20.recovery import run
from cloud.codex.p20.recovery.state import public

from . import custody, metrics, review
from .core import HASH, HERE, ZERO, digest, exact, file, load, need, save, sha

DOMAIN = "cairn-p21-offline-snapshot-1"
FILES = ("deploy.sh", "deploy.py", "transfer.py", "station.py", "detached.py")
ROLES = ("origin", "destination")
STEPS = ("offer", "ready", "release", "restored")
SIZE = 64 * 1024 * 1024
REFUSALS = {
    "origin": ["wrong_recipient", "same_boot", "repeat_release"],
    "destination": ["wrong_sender", "bit_flip", "wrong_build", "wrong_target", "repeat_apply"],
}


def contract():
    custody.baseline()
    custody.public()
    exact(digest(load(HERE / "seal.json")), review.SEAL)
    old = load(HERE.parent / "p20/rehearsal.json")
    exact(run.identity(), old["program"])
    results = metrics.verify()
    need(results["results"]["local_threshold"], "READER_HOLD")
    return {
        "program": digest({p: sha(file(HERE / p)) for p in FILES}),
        "fixture": old["program"],
        "seal": review.SEAL,
        "reader": review.version(),
        "observations": digest(results),
        "build": {k: old["memory"][k] for k in ("wheel", "environment", "image")},
        "live": False,
    }


def valid_sha(value):
    need(isinstance(value, str) and HASH.fullmatch(value) and value != ZERO, "BAD_DIGEST")
    return value


def hello(role, code, key):
    need(role in ROLES)
    return dict(role=role, key=public(key), version=digest(code), nonce=secrets.token_hex(32))


def pairing(a, b, code):
    for peer, role in zip((a, b), ROLES, strict=True):
        exact(
            peer,
            dict(
                role=role,
                key=valid_sha(peer["key"]),
                version=digest(code),
                nonce=valid_sha(peer["nonce"]),
            ),
            "PAIRING",
        )
    need(len({p[k] for p in (a, b) for k in ("key", "nonce")}) == 4, "REFLECTION")
    return dict(domain=DOMAIN, origin=a, destination=b)


def body(name, chain, peers, values):
    exact(len(chain), STEPS.index(name), "ORDER")
    return {
        "scope": DOMAIN,
        "step": name,
        "session": digest(peers),
        "previous": digest(chain),
        "evidence": values,
    }


def confirm(name, chain, peers, envelope, values):
    data = body(name, chain, peers, values)
    role = ROLES[len(chain) % 2]
    need(re.fullmatch(r"[0-9a-f]{128}", envelope["signature"]))
    claim.verify(envelope, peers[role]["key"], data)


def issue(key, peers, chain, name, values):
    envelope = claim.signed(body(name, chain, peers, values), key)
    confirm(name, chain, peers, envelope, values)
    return envelope


def offer(boot, image, trace):
    return dict(
        source=valid_sha(boot),
        disk=valid_sha(image),
        bytes=SIZE,
        trace=valid_sha(trace),
        receipts=2,
    )


def ready(original, boot):
    need(original["source"] != valid_sha(boot), "SAME_BOOT")
    return dict(target=boot, disk=original["disk"])


def release(original, receipt):
    exact(receipt, ready(original, receipt["target"]))
    return {**receipt, "source": original["source"], "apply_once": True}


def restored(permit, trace):
    return {
        **permit,
        "trace": valid_sha(trace),
        "receipts": 2,
        "excluded": 1,
        "workspace_guards": 4,
        "reindexed": 1,
    }


def consume(directory, name, row):
    # Single creation + fsync before forwarding the authorization or activating.
    need(name in {"release", "apply"})
    save(directory / name, {"name": name, "envelope": digest(row)})


def audit(data, code):
    exact(sorted(data), ["chain", "contract", "pair", "physical", "refusals", "sent"])
    exact(data["physical"], False)
    exact(data["sent"], 0)
    exact(data["contract"], code, "STALE_INSTALL")
    peers = data["pair"]
    exact(peers, pairing(peers["origin"], peers["destination"], code))
    exact(data["refusals"], REFUSALS)
    chain = data["chain"]
    exact(len(chain), 4)
    a, b = (row["payload"]["evidence"] for row in chain[:2])
    snapshot = offer(a["source"], a["disk"], a["trace"])
    accepted = ready(snapshot, b["target"])
    granted = release(snapshot, accepted)
    closed = restored(granted, snapshot["trace"])
    for i, item in enumerate([snapshot, accepted, granted, closed]):
        confirm(STEPS[i], chain[:i], peers, chain[i], item)
    return digest(data)
