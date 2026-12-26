"""Restore only authenticated, contiguous attempts, including failed first requests."""

from dataclasses import dataclass, field

from cloud.codex.p15 import identity
from cloud.codex.p15b import registry
from cloud.codex.p15b.common import read
from evaluation.development.flash.construction.trial import ledger, recount, runner
from evaluation.development.flash.construction.trial.base import encode, tree_hash
from evaluation.development.flash.construction.trial.ledger import require


def contents(folder):
    identity.check(folder, directory=True)
    return {p.name for p in folder.iterdir()}


def proofs(folder):
    return {name: read(folder / name) for name in contents(folder)}


def opened(row):
    lease = {k: v for k, v in row.items() if k not in ("grade", "bill", "raw")}
    return dict(lease, open=True, held=ledger.CAP)


@dataclass
class History:
    record: dict
    transport: str
    rows: list = field(default_factory=list, init=False)
    state: dict = field(default_factory=lambda: ledger.reconcile([]), init=False)
    chains: dict = field(default_factory=runner.chains, init=False)
    seeds: dict = field(default_factory=dict, init=False)

    def check_lease(self, lease):
        s = self.state
        index = s["done"]
        attempt = len(self.rows) + 1
        name = ledger.check_position(index, attempt, s["extras"], s["retry"], s["spent"])
        slot = ledger.SCHEDULE[index]
        expected = dict(
            position=index + 1,
            attempt=attempt,
            slot=name,
            transport=self.transport,
            open=True,
            held=ledger.CAP,
            deadline=lease["deadline"],
            prior=s["chain"],
            previous_nusd=s["spent"],
            contract=registry.binding(self.record, slot),
        )
        require(
            ledger.integer(lease["deadline"], 1) and encode(lease) == encode(expected),
            "Lease mismatch",
        )
        return slot

    def before(self, slot, raw):
        chain = self.chains[slot["feature"], slot["arm"]]
        require(
            len(chain) == slot["stage"]
            and tree_hash(chain[-1]) == raw["prior"]
            and raw["timeout"] is False,
            "Interrupted or stale session",
        )
        return chain[-1]

    def append(self, row, patch):
        """Caller verifies the signature and wire receipts before admitting the row."""
        slot = self.check_lease(opened(row))
        state = ledger.reconcile([*self.rows, row])
        raw = row["raw"]
        prior = self.before(slot, raw)
        if slot["stage"] == 1 and slot["arm"] != "N":
            require(
                self.seeds.setdefault(slot["feature"], raw["index"]) == raw["index"],
                "Unmatched seed",
            )
        if row["bill"]["lost"]:
            require(patch is None and row["grade"] is None, "Patch on loss")
        else:
            recount.verify_grade(slot, raw, row["grade"])
            tree = runner.restore(row, slot, prior, patch)
            self.chains[slot["feature"], slot["arm"]].append(tree)
        self.rows.append(row)
        self.state = state
