"""Strict local inventory for this one 03b checkpoint. Never creates private state."""

import fcntl
import os
import re
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from cloud.codex.p15 import identity
from cloud.codex.p15 import registration as old
from cloud.codex.p15b import registry
from evaluation.development.flash.construction.trial.base import digest, sha
from evaluation.development.flash.construction.trial.ledger import require

CUTOFF = 1798273984  # committed Cloud-03b report, UTC
ATTEMPT = "balance-03b.attempt"  # same O_EXCL path as the legacy caller
COVERAGE = "balance-03c.json"
ARCHIVE = Path("/tmp")
INVENTORY = "c291f737e01d91624948c7fcba373b4a495f4dd9d9599cec1b7442439269d09c"


@contextmanager
def exclusive(root):
    """Serialize across both generations. No lock-file creation or truncation."""
    identity.check(root, directory=True)
    identity.check(root / "lock")
    with (root / "lock").open("rb") as fd:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


@contextmanager
def controller(root):
    """Keep a second, independent interlock across the hand-off to admission.start."""
    identity.check(root, directory=True)
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def epoch(boot):
    require(len(boot) == 32, "Boot evidence")
    return sha(b"cairn/pre-attempt/epoch/v1\0" + boot)


def observed(after):
    seconds = [
        int(line.split()[1])
        for line in Path("/proc/stat").read_text().splitlines()
        if line.startswith("btime ")
    ]
    require(len(seconds) == 1 and seconds[0] > max(CUTOFF, after), "Unexplained host change")
    boot = identity.boot()
    require(
        sha(Path("/tmp/outer-boot-witness").read_bytes()) == boot.hex(), "Namespace discrepancy"
    )
    return epoch(boot)


def fixed(path, directory=False):
    identity.check(path, directory=directory)
    info = path.lstat()
    require(
        info.st_ctime_ns == info.st_mtime_ns and info.st_ctime < CUTOFF,
        "Post-checkpoint change",
    )
    return info.st_ctime_ns


def old_evidence():
    """Check the four original private Cloud-02 logs in place, including the paired audit."""
    folders = {}
    for name, checksum in old.AUDITED.items():
        hits = [
            p
            for p in ARCHIVE.glob("cairn-cloud.*/" + name)
            if not p.is_symlink() and p.is_file() and old.checksum(p) == checksum
        ]
        require(len(hits) == 1, "Missing or duplicated original evidence")
        item = hits[0]
        identity.check(item.parent, directory=True)
        identity.check(item)
        folders[name] = item.parent
    require(
        folders["checks.log"] == folders["facts.log"] == folders["audit.json"],
        "Split audit",
    )


def reports(folder, covered):
    expected = {ATTEMPT, COVERAGE} if covered else set()
    identity.check(folder, directory=True)
    if not covered:
        fixed(folder, True)
    counts = Counter()
    archive = {}
    hashes = Counter()
    for path in folder.iterdir():
        if path.name in expected:
            identity.check(path)
            expected.remove(path.name)
            continue
        require(
            re.fullmatch(r"(cloud03b|rehearsal)\.[a-zA-Z0-9]{8}", path.name),
            "Unexpected report, permit or attempt",
        )
        created = fixed(path, True)
        names = {p.name for p in path.iterdir()}
        if path.name.startswith("cloud03b."):
            require(names == {"out.log"}, "Unexpected 03b report")
            counts["03b"] += 1
        else:
            files = names - {"bridge.log", "controller.log"}
            require(
                len(names) == 3 and files in ({"controls.log"}, {"rehearse.log"}),
                "Unexpected 03 report",
            )
            counts[files.pop()] += 1
        archived = {}
        for p in path.iterdir():
            stamp = fixed(p)
            value = old.checksum(p)
            hashes[value] += 1
            archived[p.name] = [stamp, value]
        archive[path.name] = [created, archived]
    require(
        not expected and counts == {"03b": 7, "controls.log": 2, "rehearse.log": 2},
        "Missing evidence",
    )
    for seal, names in (
        (old.SEAL, ("controls.log", "rehearse.log")),
        (registry.CERT, ("controls", "rehearsal")),
    ):
        evidence = old.read(seal)["payload"]["evidence"]
        require(all(hashes[evidence[k]] == 1 for k in names), "Unverified transcript")
    return digest(archive)


def inventory(root, covered=False):
    identity.pristine(root)
    created = fixed(root, True)
    times = {k: fixed(root / k) for k in ("identity", "boot", "instance", "lock")}
    require(
        all(0 <= created - t < 1_000_000_000 for t in times.values())
        and (root / "lock").stat().st_size == 0
        and (root / "instance").stat().st_size == (root / "identity").stat().st_size == 32,
        "Identity metadata",
    )
    original = epoch((root / "boot").read_bytes())
    old_evidence()
    snapshot = digest(
        dict(
            origin=original,
            times=times,
            created=created,
            transcripts=reports(root / "reports", covered),
        )
    )
    return original, snapshot


def check(root, covered=False):
    original, snapshot = inventory(root, covered)
    require(snapshot == INVENTORY, "Private inventory drift")
    return original
