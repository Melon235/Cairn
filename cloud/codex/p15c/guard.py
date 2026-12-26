"""Guards for a new boot before the first account attempt. There is no resume path."""

import os
import re
import secrets
import time

from cloud.codex.p15 import claim, identity
from cloud.codex.p15 import registration as old
from cloud.codex.p15b import admission, registry
from cloud.codex.p15b.attest import once
from cloud.codex.p15b.common import ROOT, read, save
from evaluation.development.flash.construction.trial import protocol
from evaluation.development.flash.construction.trial.base import digest, encode, sha
from evaluation.development.flash.construction.trial.ledger import require

from . import inventory, proof

git = claim.git
BARRIER = "Cloud-03c single check interlock "
FORBIDDEN = (
    claim.MARKER,
    "evaluation/development/flash/construction/trial/results",
    ":(glob)**/consumed",
    ":(glob)**/authorized.sha",
    ":(glob)**/admitted.json",
    ":(glob)**/yard-signing.bin",
    ":(glob)**/balance-03*.attempt",
    ":(glob)**/leases/**",
)


def history(head, record, enrolling):
    require(
        os.getcwd() == str(ROOT)
        and not protocol.SEALED.exists()
        and not (ROOT / claim.MARKER).exists()
        and not (ROOT / ".git/info/grafts").exists()
        and not (ROOT / ".git/objects/info/alternates").exists()
        and git("rev-parse", "--is-shallow-repository") == "false"
        and git("symbolic-ref", "HEAD") == claim.REF
        and git("rev-parse", "HEAD") == head
        and git("remote", "get-url", "--all", "origin") == claim.ORIGIN
        and git("remote", "get-url", "--push", "--all", "origin") == claim.ORIGIN
        and not git("for-each-ref", "refs/replace")
        and not git("rev-list", "--all", "--reflog", "--not", head)
        and not git(
            "log", "--all", "--reflog", "--full-history", "--format=%H", "--", *FORBIDDEN
        ),
        "Unexpected history",
    )
    refs = git("ls-remote", "--refs", "origin").splitlines()
    require(f"{head}\t{claim.REF}" in refs, "Remote moved")
    for line in refs:
        other, ref = line.split()
        if ref != claim.REF:
            git("merge-base", "--is-ancestor", other, proof.BASE)
    git("fsck", "--full", "--no-dangling")
    orphans = git("fsck", "--full", "--unreachable", "--no-reflogs")
    require(
        all(line.startswith("unreachable blob ") for line in orphans.splitlines()),
        "Unreconciled Git objects",
    )
    if enrolling and head == proof.BASE:
        git("diff", "--quiet")
        require(
            not git("ls-files", "--others", "--exclude-standard")
            and set(git("diff", "--cached", "--name-only").splitlines()) == proof.code_paths()
            and set(git("diff", "--cached", "--name-only", "--diff-filter=A").splitlines())
            == proof.code_paths(),
            "Stage only the new reviewed files",
        )
    else:
        admission.check_head(head, record)
    for name in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
        require(git("var", name), "Git identity missing")
    git("read-tree", "--dry-run", head, index="/tmp/preflight-index")


def keys(root, record):
    """Recover only the two already enrolled identities, after inventory checks."""
    for name in ("identity", "instance"):
        identity.check(root / name)
    parent = registry.Ed25519PrivateKey.from_private_bytes((root / "identity").read_bytes())
    location = sha(str(root).encode() + (root / "instance").read_bytes())
    previous = old.read(old.PUBLIC)["identity"]
    require(
        previous == dict(public=parent.public_key().public_bytes_raw().hex(), instance=location)
        and previous["public"] == registry.authority(),
        "Original signer or instance changed",
    )
    key = registry.Ed25519PrivateKey.from_private_bytes(
        registry.HKDF(
            algorithm=registry.hashes.SHA256(),
            length=32,
            salt=bytes.fromhex(registry.ANCHOR),
            info=registry.VERSION.encode(),
        ).derive(parent.private_bytes_raw())
    )
    require(
        record["identity"]
        == dict(public=key.public_key().public_bytes_raw().hex(), instance=location),
        "03b signer changed",
    )
    return parent, key


def certify(parent):
    """Write a new public offline link. No change to any private file or git ref."""
    root = identity.ROOT
    with inventory.controller(root), inventory.exclusive(root):
        record = proof.pinned(public_only=False)
        history(parent, record, True)
        source = inventory.check(root)
        n, prior, current, seen = proof.lineage(record, parent, source)
        after = int(git("show", "-s", "--format=%ct", parent))
        now = inventory.observed(after)
        require(now != current and now not in seen, "No unique pre-start change")
        original = keys(root, record)
        link = proof.sign(record, parent, prior, n + 1, current, now, original)
        proof.verify_link(link, record, n + 1, parent, prior, current, seen)
        require(
            inventory.check(root) == source
            and inventory.observed(after) == now
            and claim.remote() == parent,
            "State moved",
        )
        path = ROOT / proof.filename(n + 1)
        require(path.parent.resolve() == path.parent and path.parent.is_dir(), "Chain path")
        with path.open("xb") as out:
            out.write((encode(link) + "\n").encode())
            out.flush()
            os.fsync(out.fileno())
        identity.sync(path.parent)
        return digest(link)


def barrier(review, certificate, nonce):
    require(re.fullmatch("[a-f0-9]{64}", nonce), "Interlock nonce")
    return dict(
        purpose="spend-one-account-check-only",
        review=review,
        continuity=certificate,
        nonce=nonce,
    )


def check_commit(head, review, signed, certificate):
    expected = barrier(review, certificate, signed["payload"]["nonce"])
    claim.verify(signed, registry.authority(), expected)
    require(
        head != review
        and git("show", "-s", "--format=%P", head) == review
        and git("rev-parse", head + "^{tree}") == git("rev-parse", review + "^{tree}")
        and git("show", "-s", "--format=%B", head) == BARRIER + encode(signed),
        "Missing one-shot barrier",
    )


def coverage(attempt, head, when, auth, enough):
    return dict(
        attempt=digest(attempt), barrier=head, result=once.statement(when, auth, enough)
    )


def receipt(root, head, review, certificate):
    attempt = read(root / "reports" / inventory.ATTEMPT)
    check_commit(head, review, attempt, certificate)
    report = read(root / "reports" / inventory.COVERAGE)
    outcome = report["payload"]["result"]
    when = outcome["checked_utc"]
    require(type(when) is int and 0 < when <= int(time.time()), "Check timestamp")
    claim.verify(
        report,
        registry.authority(),
        coverage(attempt, head, when, outcome["authenticated"], outcome["sufficient"]),
    )
    require(
        outcome["authenticated"] is True and outcome["sufficient"] is True,
        "Account coverage not established",
    )
    return digest(report)


def verify(review, expected, covered):
    """Caller holds both locks, or is the child of that locked controller."""
    record = proof.pinned(public_only=False)
    root = identity.ROOT
    original = inventory.check(root, covered)
    head = git("rev-parse", "HEAD")
    history(head, record, False)
    n, certificate, target, _ = proof.lineage(record, review, original)
    require(
        n > 0
        and certificate == expected
        and target == inventory.observed(int(git("show", "-s", "--format=%ct", review + "^"))),
        "No signed continuity for this boot",
    )
    if covered:
        coverage_id = receipt(root, head, review, certificate)
    else:
        require(head == review, "Stale authorization")
        coverage_id = None
    signers = keys(root, record)
    return head, record, signers, coverage_id


def interlock(root, review, certificate, parent):
    """After direct approval only. Even an ambiguous push burns the private attempt."""
    signed = claim.signed(barrier(review, certificate, secrets.token_hex(32)), parent)
    save(root / "reports" / inventory.ATTEMPT, signed)
    require(claim.remote() == review == git("rev-parse", "HEAD"), "Stale review")
    commit = git(
        "commit-tree",
        git("rev-parse", review + "^{tree}"),
        "-p",
        review,
        "-m",
        BARRIER + encode(signed),
    )
    check_commit(commit, review, signed, certificate)
    git("push", "--no-follow-tags", "origin", f"{commit}:{claim.REF}")
    require(claim.remote() == commit, "Unconfirmed interlock")
    git("update-ref", claim.REF, commit, review)  # identical tree, strict compare-and-swap
    require(
        git("rev-parse", "HEAD") == commit and not git("status", "--porcelain"),
        "Unconfirmed local interlock",
    )
    return signed, commit


def account_once(review, certificate, token):
    """Never invoked by status, certification, verification, or trial execution."""
    root = identity.ROOT
    with inventory.controller(root), inventory.exclusive(root):
        _, _, (parent, _), _ = verify(review, certificate, False)
        attempt, commit = interlock(root, review, certificate, parent)
        auth, ok = once.check_only(token)
        signed = claim.signed(coverage(attempt, commit, int(time.time()), auth, ok), parent)
        save(root / "reports" / inventory.COVERAGE, signed)
        receipt(root, commit, review, certificate)
