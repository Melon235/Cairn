"""Reconcile the one observed OverlayFS copy-up. No writes, secrets or network."""

import datetime
import subprocess

from cloud.codex.p15 import identity
from cloud.codex.p15b.common import read
from cloud.codex.p15c import inventory
from evaluation.development.flash.construction.trial.base import digest
from evaluation.development.flash.construction.trial.ledger import require


def stat(path, *args):
    return subprocess.check_output(
        ["/usr/bin/stat", *args, str(path)],
        env={"LANG": "C", "TZ": "UTC"},
        text=True,
        timeout=5,
    ).strip()


def birth(path):
    stamp, fraction = stat(path, "--format=%w").split(".")
    nanos, zone = fraction.split()
    require(len(nanos) == 9 and nanos.isdigit() and zone == "+0000", "Missing birth time")
    dt = datetime.datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
    return int(dt.replace(tzinfo=datetime.UTC).timestamp()) * 10**9 + int(nanos)


def transition(layout, committed, signed):
    """The two copy-ups precede the sole attempt. No arbitrary ctime substitution."""
    root, reports, attempt, receipt = layout
    billion = 10**9
    require(
        root["mtime"] < inventory.CUTOFF * billion
        and inventory.CUTOFF * billion < root["birth"] <= root["ctime"]
        and root["ctime"] == reports["birth"] <= attempt["birth"]
        and attempt["birth"] <= attempt["ctime"] == attempt["mtime"]
        and attempt["ctime"] <= reports["ctime"] == reports["mtime"] == receipt["birth"]
        and receipt["birth"] <= receipt["ctime"] == receipt["mtime"]
        and root["birth"] // billion == committed == attempt["ctime"] // billion
        and committed <= signed == receipt["ctime"] // billion,
        "Unexplained filesystem history",
    )


def material(root, committed):
    identity.pristine(root)
    directory = root / "reports"
    attempt = directory / inventory.ATTEMPT
    receipt = directory / inventory.COVERAGE
    inventory.old_evidence()
    transcripts = inventory.reports(directory, covered=True)
    require(stat(root, "-f", "--format=%T") == "overlayfs", "Different storage")
    paths = (root, directory, attempt, receipt)
    info = [p.lstat() for p in paths]
    require(len({s.st_dev for s in info}) == 1, "Split volume")
    layout = [
        dict(
            mtime=s.st_mtime_ns,
            ctime=s.st_ctime_ns,
            birth=birth(p),
            mode=s.st_mode,
            links=s.st_nlink,
        )
        for p, s in zip(paths, info, strict=True)
    ]
    when = read(receipt)["payload"]["result"]["checked_utc"]
    transition(layout, committed, when)
    times = {k: inventory.fixed(root / k) for k in ("identity", "boot", "instance", "lock")}
    created = info[0].st_mtime_ns
    require(
        all(0 <= created - t < 10**9 for t in times.values())
        and (root / "lock").stat().st_size == 0
        and (root / "instance").stat().st_size == (root / "identity").stat().st_size == 32,
        "Identity metadata",
    )
    original = inventory.epoch((root / "boot").read_bytes())
    # At the original signed checkpoint ctime == mtime for this root. Its
    # retained mtime must reproduce the entire previously committed digest.
    require(
        digest(dict(origin=original, times=times, created=created, transcripts=transcripts))
        == inventory.INVENTORY,
        "Original inventory mismatch",
    )
    require(
        all(
            (p.lstat().st_ctime_ns, p.lstat().st_ino) == (s.st_ctime_ns, s.st_ino)
            for p, s in zip(paths, info, strict=True)
        ),
        "Concurrent mutation",
    )
    return original, digest(dict(layout=layout, attempt=read(attempt), receipt=read(receipt)))
