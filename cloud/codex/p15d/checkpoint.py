"""Bind the same account barrier, original boot, ledger and a single additive repair."""

import os
import re

from cloud.codex.p15 import claim, identity
from cloud.codex.p15 import registration as old
from cloud.codex.p15b import registry
from cloud.codex.p15b.common import ROOT
from cloud.codex.p15c import guard, inventory, proof
from evaluation.development.flash.construction.trial.base import digest, encode
from evaluation.development.flash.construction.trial.ledger import require

from . import witness

REVIEW = "4954c9cc931b36c0e39692a148c7789a0a75fe14"
CERT = "fa1336acc154504c44b9bdb544a2ca892605a1ab3ba0f17dedfe082b9feda8b2"
BARRIER = "53f9e798073441add2d2820615f205fade99d29f"
WITNESS = "b14707f4877207dd426265254f37e74dd85b10f58b6ac0376359a49eaf91c261"
PUBLIC = "cloud/codex/p15d/preflight.json"
FILES = {
    "cloud/codex/p15d/" + f
    for f in ("__init__.py", "witness.py", "checkpoint.py", "entry.py", "trusted.sh", "test.sh")
} | {"cloud/codex/Cloud-03d.md", "tests/integration/p15d_case.py"}
git = claim.git


def additions(parent, head, paths):
    require(
        re.fullmatch("[a-f0-9]{40}", head)
        and git("show", "-s", "--format=%P", head) == parent
        and set(git("diff", "--name-status", "--no-renames", parent, head).splitlines())
        == {"A\t" + p for p in paths},
        "Unexpected changes",
    )
    for f in paths:
        path = ROOT / f
        require(
            path.resolve() == path
            and path.is_file()
            and git("ls-tree", head, "--", f).startswith("100644 blob ")
            and git("rev-parse", head + ":" + f) == git("hash-object", "--no-filters", f),
            "File drift",
        )


def statement(code):
    additions(BARRIER, code, FILES)
    return dict(
        purpose="cloud-03d-verified-copy-up-only",
        authorizes_launch=False,
        authorizes_account=False,
        reviewed=REVIEW,
        continuity=CERT,
        barrier=BARRIER,
        witness=WITNESS,
        registration=proof.REGISTRATION,
        inventory=inventory.INVENTORY,
        protocol=old.CLOUD,
        code=code,
        files={f: old.checksum(ROOT / f) for f in sorted(FILES)},
    )


def signatures(record, data, envelope):
    require(set(envelope) == {"authority", "runner"}, "Missing signatures")
    for name, pub in (
        ("authority", registry.authority()),
        ("runner", record["identity"]["public"]),
    ):
        require(encode(envelope[name]["payload"]) == encode(data), "Altered scope")
        claim.verify(envelope[name], pub, data)


def public(head, record):
    additions(git("rev-parse", head + "^"), head, {PUBLIC})
    data = statement(git("rev-parse", head + "^"))
    link = old.read(ROOT / PUBLIC)
    signatures(record, data, link)
    return digest(link)


def local(record):
    root = identity.ROOT
    # Always consume the old receipt as evidence. There is no query path.
    coverage = guard.receipt(root, BARRIER, REVIEW, CERT)
    source, witness_id = witness.material(root, int(git("show", "-s", "--format=%ct", BARRIER)))
    require(witness_id == WITNESS, "Changed copy-up or receipt")
    n, certificate, target, _ = proof.lineage(record, REVIEW, source)
    require(
        n == 1
        and certificate == CERT
        and target == inventory.observed(int(git("show", "-s", "--format=%ct", REVIEW + "^"))),
        "Original host or certificate changed",
    )
    return coverage


def verify(head, expected):
    record = proof.pinned(False)
    guard.history(head, record, False)
    require(public(head, record) == expected, "Unreviewed repair")
    coverage = local(record)
    _, key = guard.keys(identity.ROOT, record)
    return head, record, key, coverage


def seal(code):
    root = identity.ROOT
    with inventory.controller(root), inventory.exclusive(root):
        record = proof.pinned(False)
        guard.history(code, record, False)
        data = statement(code)
        coverage = local(record)
        parent, key = guard.keys(root, record)
        envelope = dict(authority=claim.signed(data, parent), runner=claim.signed(data, key))
        signatures(record, data, envelope)
        require(
            claim.remote() == code and local(record) == coverage and statement(code) == data,
            "Moved during verification",
        )
        path = ROOT / PUBLIC
        with path.open("xb") as output:
            output.write((encode(envelope) + "\n").encode())
            output.flush()
            os.fsync(output.fileno())
        identity.sync(path.parent)
        return digest(envelope)


if __name__ == "__main__":
    head = git("rev-parse", "HEAD")
    record = proof.pinned(True)
    require(proof.lineage(record, REVIEW)[1] == CERT, "Missing 03c attestation")
    print("PUBLIC", head, public(head, record))
