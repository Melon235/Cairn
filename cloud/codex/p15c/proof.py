"""A public, append-only chain of offline transitions. No start or account authority."""

import json
import re
from pathlib import Path

from cloud.codex.p15 import claim
from cloud.codex.p15 import registration as old
from cloud.codex.p15.gate import no_duplicates
from cloud.codex.p15b import registry
from cloud.codex.p15b.common import ROOT
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import digest, encode
from evaluation.development.flash.construction.trial.ledger import require

from . import inventory

BASE = "6b348d7ffa56f6dc7d6ccb56f63cc98c84e738e7"
REGISTRATION = "31c5de4f0974f534bd4809bee33c9dce6f7f1bfc3ab93cf87ff0cfa93da8720a"
CERTIFICATE = "7d96eae8712884fec47d9a108b11169dea419b32933d4670d9f5a85f04da8b79"
HERE = Path(__file__).resolve().parent
PREFIX = "cloud/codex/p15c/"
DOC = "cloud/codex/Cloud-03c.md"
TEST = "tests/integration/p15c_case.py"
FILES = (
    "__init__.py",
    "entry.py",
    "inventory.py",
    "proof.py",
    "guard.py",
    "trusted.sh",
    "test.sh",
    "precheck.py",
)
ZERO = dict(sessions=0, requests=0, attempts=0, starts=0, open_leases=0, spent_nusd=0, holds=0)
git = claim.git


def pinned(public_only):
    record = registry.verify(public_only=public_only)
    first = old.read(old.PUBLIC)
    seal = old.read(old.SEAL)
    claim.verify(
        seal, registry.authority(), old.attestation(first, seal["payload"]["evidence"])
    )
    require(
        digest(record) == REGISTRATION
        and old.checksum(registry.CERT) == CERTIFICATE
        and first["identity"]["instance"] == record["identity"]["instance"]
        and record["prior_trial"]
        == dict(
            requests=0,
            sessions=0,
            spent_nusd=0,
            open_leases=0,
            basis="migration record, operator statement and local inventory",
        )
        and len(ledger.SCHEDULE) == 72
        and ledger.RETRIES == 6
        and ledger.STARTS == 78
        and ledger.LIMIT == 10_000_000_000
        and ledger.CAP == 786432000,
        "Unknown contract or non-zero handover",
    )
    return record


def executors():
    paths = [HERE / name for name in FILES] + [ROOT / TEST]
    require(
        all(p.is_file() and p.resolve() == p for p in paths)
        and {p.name for p in HERE.iterdir()} <= set(FILES) | {"chain", "__pycache__"},
        "Unexpected executors",
    )
    return {str(p.relative_to(ROOT)): old.checksum(p) for p in paths}


def code_paths():
    return {*executors(), DOC}


def filename(n):
    return f"{PREFIX}chain/{n:04d}.json"


def registration(record):
    return dict(
        version="yard-cloud-03c-v1",
        previous=REGISTRATION,
        certificate=CERTIFICATE,
        base=BASE,
        original=registry.ANCHOR,
        protocol=old.CLOUD,
        identity=digest(record["identity"]),
        authority=digest(registry.authority()),
        inventory=inventory.INVENTORY,
        executors=executors(),
        report=old.checksum(ROOT / DOC),
        account="one signed same-tree barrier before the single GET",
        launch="unchanged 03b admission, journal, egress and regrade",
    )


def statement(record, number, parent, previous, origin, target):
    require(
        re.fullmatch("[a-f0-9]{40}", parent)
        and all(re.fullmatch("[a-f0-9]{64}", x) for x in (origin, target, previous))
        and origin != target,
        "Invalid transition",
    )
    return dict(
        purpose="pre-attempt-continuity-only",
        authorizes_launch=False,
        authorizes_account=False,
        sequence=number,
        parent=parent,
        previous=previous,
        registration=registration(record),
        zero=ZERO,
        source=origin,
        destination=target,
    )


def verify_link(link, record, number, parent, previous, origin, seen):
    require(set(link) == {"authority", "runner"}, "Envelope")
    data = link["authority"]["payload"]
    target = data["destination"]
    require(target not in seen, "Epoch reused")
    expected = statement(record, number, parent, previous, origin, target)
    require(
        encode(data) == encode(expected) == encode(link["runner"]["payload"]),
        "Modified attestation",
    )
    claim.verify(link["authority"], registry.authority(), expected)
    claim.verify(link["runner"], record["identity"]["public"], expected)
    return target


def lineage(record, head, original=None):
    """Independently reconstruct every hop from the reviewed 03b commit."""
    require(re.fullmatch("[a-f0-9]{40}", head), "Invalid review")
    git("merge-base", "--is-ancestor", BASE, head)
    commits = git("rev-list", "--reverse", BASE + ".." + head).splitlines()
    parent, previous, current = BASE, REGISTRATION, original
    seen = set()
    for n, commit in enumerate(commits, 1):
        path = filename(n)
        changed = set(git("diff", "--no-renames", "--name-only", parent, commit).splitlines())
        require(
            git("show", "-s", "--format=%P", commit) == parent
            and changed == ({path} | (code_paths() if n == 1 else set())),
            "Non-linear or unauthorized change",
        )
        raw = git("show", commit + ":" + path)
        link = json.loads(raw, object_pairs_hook=no_duplicates)
        require(raw == encode(link), "Non-canonical certificate")
        if current is None:
            current = link["authority"]["payload"]["source"]
        seen.add(current)
        current = verify_link(link, record, n, parent, previous, current, seen)
        previous, parent = digest(link), commit
    if commits:
        for path in executors():
            require(
                git("rev-parse", head + ":" + path) == git("hash-object", "--no-filters", path),
                "Uncommitted code",
            )
    require(parent == head, "Missing head")
    return len(commits), previous, current, seen


def sign(record, parent, previous, number, source, target, keys):
    data = statement(record, number, parent, previous, source, target)
    return dict(authority=claim.signed(data, keys[0]), runner=claim.signed(data, keys[1]))


if __name__ == "__main__":
    import sys

    require(len(sys.argv) == 2, "Provide the review SHA")
    record = pinned(public_only=True)
    count, certificate, _, _ = lineage(record, sys.argv[1])
    require(count > 0, "Missing transition")
    print("PUBLIC", count, certificate, digest(registration(record)))
