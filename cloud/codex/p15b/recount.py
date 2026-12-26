"""Portable Cloud recount. Use --regrade for a second full isolated grading pass."""

import argparse
import json
from contextlib import nullcontext
from pathlib import Path

from evaluation.development.flash.construction.trial import ledger, recount
from evaluation.development.flash.construction.trial.ledger import require

from . import audit, registry
from .common import read
from .regrade import isolated


def recount_bundle(bundle, record, regrade):
    with isolated() if regrade else nullcontext() as compare:
        rows, results, state = audit.portable(bundle, record, compare)
    require(ledger.reconcile(rows, complete=True) == state, "Incomplete ledger")
    return recount.summaries(rows, results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--regrade", action="store_true")
    args = parser.parse_args()
    record = registry.verify(public_only=True)
    print(
        json.dumps(
            recount_bundle(read(args.archive.resolve()), record, args.regrade), sort_keys=True
        )
    )
