"""Seal successful test transcripts only. Never issues a real launch or account request."""

import os
import re
import sys
from pathlib import Path

from cloud.codex.p15 import identity
from evaluation.development.flash.construction.trial.base import sha
from evaluation.development.flash.construction.trial.ledger import require

from .. import registry


def report(folder):
    identity.check(folder, directory=True)
    require(folder.parent == identity.ROOT / "reports", "Only private reports")
    path = folder / "out.log"
    identity.check(path)
    data = path.read_text()
    require(
        data.endswith("SUCCESS\n")
        and not any(
            s in data
            for s in (
                "FAILED",
                "Error",
                "FROZEN",
                "ERROR",
                "skipped",
                "failed",
                "warnings summary",
            )
        ),
        "Unsuccessful run",
    )
    return data


def rehearsal(data):
    rows = re.findall(
        r"^SETTLED done=(\d+) attempt=(\d+) requests=(\d+) upper_nusd=(\d+)$", data, re.M
    )
    expected = [(str(i), str(i + 1), "5", str(786432000 + 184500 * i)) for i in range(1, 13)]
    require(
        rows == expected
        and data.count("READY\n") == 1
        and data.count("CLAIMED commit=") == 1
        and data.count("PREPARE position=") == 13
        and data.count("UNANSWERED") == 1
        and "UNANSWERED done=0 attempt=1 requests=1 upper_nusd=786432000\n" in data
        and "CLEAN\nRECONCILED 12 13 61 REGRADES 12\n" in data
        and re.search(r"^1 passed in ", data, re.M),
        "Incomplete batch evidence",
    )
    return sha(data.encode())


def main():
    require(
        not {"DEEPSEEK_API_KEY", "DSH_HOME", "NODE_OPTIONS", "CAIRN_DSN"} & os.environ.keys(),
        "Clean process required",
    )
    first, second = map(Path, sys.argv[1:])
    full = rehearsal(report(first))
    checks = report(second)
    require(
        re.search(r"^52 passed, 1 deselected in ", checks, re.M)
        and "72 POSITIONS 78 ATTEMPTS" in checks
        and "BUDGET CLOSED" in checks,
        "Incomplete controls",
    )
    print("SEALED", registry.seal(dict(rehearsal=full, controls=sha(checks.encode()))))


if __name__ == "__main__":
    main()
