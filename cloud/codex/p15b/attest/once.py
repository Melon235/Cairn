"""One owner-authorized balance check. No inference, account details or second request."""

import os
import sys
import time
from decimal import Decimal
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from cloud.codex.p15 import claim, identity
from cloud.codex.p15b import provider, registry
from cloud.codex.p15b.common import read, save
from cloud.codex.p15b.entry import protect
from evaluation.development.flash.construction.trial.base import digest
from evaluation.development.flash.construction.trial.ledger import require

COVER = {"USD": Decimal("10.00"), "CNY": Decimal("66.67")}
NAME = "balance-03b.json"


def enough(response):
    for info in response["balance_infos"]:
        threshold = COVER.get(info["currency"])
        if threshold is None:
            continue
        value = Decimal(str(info["total_balance"]))
        if value.is_finite() and value >= threshold and response["is_available"] is True:
            return True
    return False


def check_only(token):
    import json

    from cloud.codex.p15.gate import no_duplicates

    status, _, body = provider.request(token)
    if status != 200:
        return False, False
    return True, enough(json.loads(body, object_pairs_hook=no_duplicates))


def statement(when, auth, ok):
    return dict(
        purpose="one-read-only-budget-check",
        basis=registry.ANCHOR,
        checked_utc=when,
        authenticated=auth,
        sufficient=ok,
    )


def verify():
    identity.pristine(identity.ROOT)
    report = read(identity.ROOT / "reports" / NAME)
    when = report["payload"]["checked_utc"]
    require(type(when) is int and 0 < when <= int(time.time()), "Check timestamp")
    claim.verify(report, registry.authority(), statement(when, True, True))
    return digest(report)


def main():
    protect()
    os.umask(0o077)
    require(
        sys.argv[1:] == ["--once"] and os.environ.get("GITHUB_ACTIONS") is None, "Manual only"
    )
    token = os.environ.pop("DEEPSEEK_API_KEY", None)
    require(bool(token), "Missing runtime binding")
    identity.pristine(identity.ROOT)
    root = identity.ROOT / "reports"
    require(not (root / NAME).exists(), "Already checked")
    require(identity.boot() == (identity.ROOT / "boot").read_bytes(), "Wrong instance")
    identity.exclusive(root / "balance-03b.attempt", b"")
    auth, ok = check_only(token)
    del token
    key, desc = identity.local()
    require(desc["public"] == registry.authority(), "Unknown signer")
    report = claim.signed(statement(int(time.time()), auth, ok), key)
    save(root / NAME, report)
    print("AUTH", auth, "SUFFICIENT", ok, flush=True)
    verify()


if __name__ == "__main__":
    try:
        main()
    except BaseException as exc:
        print("FROZEN", type(exc).__name__, flush=True)
        sys.exit(1)
