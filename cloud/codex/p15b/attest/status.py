"""Redacted, read-only status. Never opens the provider binding or signer."""

import fcntl

from cloud.codex.p15 import identity
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.ledger import require

from ..common import read


def status(root):
    identity.check(root, directory=True)
    identity.check(root / "lock")
    with (root / "lock").open("rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            busy = False
        except BlockingIOError:
            busy = True
        # Never hold a lock during file traversal.
    if not (root / "started").exists():
        identity.pristine(root)
        return dict(state="PREPARING" if busy else "UNUSED")
    folder = root / "batch"
    rows = []
    pending = None
    for i, path in enumerate(sorted((folder / "leases").glob("*.json")), 1):
        require(path.name == f"{i:03d}.json" and pending is None, "Ledger order")
        row = read(path)
        if row["open"]:
            pending = row
        else:
            rows.append(row)
    totals = ledger.reconcile(rows)
    phase = "RUNNING" if busy else "START_CONSUMED"
    if (folder / "receipts.json").is_file():
        phase = "ARCHIVED"
    if (folder / "summary.json").is_file():
        phase = "COMPLETE"
    result = dict(
        state=phase,
        settled=totals["done"],
        attempts=len(rows) + int(pending is not None),
        settled_upper_nusd=totals["spent"],
        open_lease=pending is not None,
    )
    if pending:
        number = str(pending["attempt"])
        holds = list((folder / "relay" / number).glob("*.hold"))
        amount = totals["spent"] + ledger.CAP
        if holds:
            last = max(holds, key=lambda p: int(p.stem))
            amount = read(last)["payload"]["ceiling"]
        require(totals["spent"] <= amount <= ledger.LIMIT, "Hold outside budget")
        result.update(open_ceiling_nusd=amount, holds=len(holds))
    return result
