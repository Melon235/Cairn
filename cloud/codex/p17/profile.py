"""Count verified product failures. Never expose trial rows, checks, task IDs or usage."""

import fcntl
import json
from collections import Counter

from cloud.codex.p15 import identity
from cloud.codex.p15b import audit
from cloud.codex.p15b.common import read
from cloud.codex.p16 import incident
from cloud.codex.p16.history import proofs
from evaluation.development.flash.construction.trial import ledger, recount


def failures(grades):
    counts = Counter()
    for grade in grades:
        if grade["minimum"] != "pass":
            continue
        counts["minimum"] += 1
        gates = grade["gates"]
        failed = [k for k in recount.PRODUCT if not gates[k]]
        if failed:
            counts["missed"] += 1
            counts["+".join(failed) if gates["built"] else "build"] += 1
        if gates["built"] and not gates["regression"]:
            for key in ("upgrade", "recovery"):
                counts[key] += int(not grade["checks"]["regression"][key])
    return dict(counts)


def profile(root):
    summary = incident.inspect(root)
    ledger.require(summary["state"] == "FROZEN" and not summary["retry_allowed"], "State")
    with (root / "lock").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        record = incident.registration(root)
        batch = root / "batch"
        grades = []
        for n in range(1, summary["closed"] + 1):
            row = read(batch / "leases" / f"{n:03d}.json")
            entry = dict(
                receipt=row,
                proofs=proofs(batch / "relay" / str(n)),
                **read(batch / "signed" / str(n)),
            )
            audit.verify_entry(entry, record, incident.START)
            ledger.require(row["position"] == n, "Non-contiguous")
            recount.verify_grade(ledger.SCHEDULE[n - 1], row["raw"], row["grade"])
            grades.append(row["grade"])
        return failures(grades)


if __name__ == "__main__":
    try:
        print(json.dumps(profile(identity.ROOT), sort_keys=True))
    except Exception:
        raise SystemExit("UNVERIFIED") from None
