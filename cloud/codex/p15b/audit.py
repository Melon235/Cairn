"""Independent, portable signature and cost reconciliation. No private key or network."""

from cloud.codex.p15 import claim, gate, tls
from evaluation.development.flash.construction.trial import ledger, recount, runner, tickets
from evaluation.development.flash.construction.trial.base import digest, tree_hash
from evaluation.development.flash.construction.trial.ledger import require
from evaluation.development.flash.pilot.billing import price

from . import registry
from .common import read, save


def verify_wire(public, entry):
    row = entry["receipt"]
    proofs = entry["proofs"]
    lease = {k: v for k, v in row.items() if k not in ("grade", "bill", "raw")}
    lease.update(open=True, held=ledger.CAP)
    slot = ledger.SCHEDULE[row["position"] - 1]
    spec = dict(
        arm=slot["arm"],
        tools=ledger.tools(slot["arm"]),
        prompt=tickets.prompt(slot["feature"], slot["stage"]),
    )
    grant = proofs["grant"]
    claim.verify(
        grant,
        public,
        dict(lease=digest(lease), route=tls.ENDPOINT, version=gate.VERSION, spec=digest(spec)),
    )
    expected = {"grant"}
    for ev in row["raw"]["events"]:
        kind = ev["type"]
        if kind not in {"request", "settled", "unsettled"}:
            continue
        n = ev["n"]
        if kind == "request":
            step = "hold"
            meter = row["raw"]["meter"][2 * n - 2]
            fields = dict(body=ev["body_sha256"], reserve=ledger.CAP, ceiling=meter["ceiling"])
        elif kind == "settled":
            step = "settled"
            fields = dict(
                charge=price(ev["usage"]),
                **{k: ev[k] for k in ("reply_sha256", "model", "why", "usage")},
            )
        else:
            step = "lost"
            fields = dict(upper=ledger.CAP)
        name = f"{n}.{step}"
        claim.verify(proofs[name], public, dict(grant=digest(grant), n=n, step=step, **fields))
        expected.add(name)
    require(set(proofs) == expected, "Extra proofs")


def verify_entry(entry, record, marker):
    require(set(entry) == {"receipt", "proofs", "signature", "patch"}, "Entry fields")
    row = entry["receipt"]
    public = record["identity"]["public"]
    claim.verify(
        entry["signature"],
        public,
        dict(
            registration=digest(record),
            marker=marker,
            row=digest(row),
            proofs=digest(entry["proofs"]),
            patch=digest(entry["patch"]),
        ),
    )
    require(row["transport"] == "official", "Unexpected transport")
    verify_wire(public, entry)


def verify_all(entries, record, marker, regrade=None):
    rows = []
    for entry in entries:
        verify_entry(entry, record, marker)
        rows.append(entry["receipt"])
    state = ledger.reconcile(rows)
    require(state["done"] == len(ledger.SCHEDULE) and not state["retry"], "Incomplete")
    chains = runner.chains()
    seeds = {}
    attempts = []
    results = []
    for e in entries:
        row = e["receipt"]
        slot = ledger.SCHEDULE[row["position"] - 1]
        feature, stage, arm = slot["feature"], slot["stage"], slot["arm"]
        chain = chains[feature, arm]
        raw = row["raw"]
        require(
            row["contract"] == registry.binding(record, slot)
            and raw["prior"] == tree_hash(chain[-1])
            and len(chain) == stage,
            "Contract or lineage",
        )
        if stage == 1 and arm != "N":
            require(seeds.setdefault(feature, raw["index"]) == raw["index"], "Unmatched seed")
        attempts.append(row)
        if row["bill"]["lost"]:
            require(e["patch"] is None and row["grade"] is None, "Patch on loss")
            continue
        prior = chain[-1]
        after = runner.restore(row, slot, prior, e["patch"])
        grade = row["grade"]
        recount.verify_grade(slot, raw, grade)
        if regrade is not None:
            regrade(slot, prior, after, raw, grade)
        chain.append(after)
        results.append(
            dict(
                **slot,
                **grade,
                contract=row["contract"],
                elapsed_ms=sum(a["raw"]["wall_ms"] for a in attempts),
                cost_nusd=sum(a["bill"]["cost_nusd"] for a in attempts),
                retried=len(attempts) > 1,
            )
        )
        attempts = []
    require(
        len(seeds) == len({s["feature"] for s in ledger.SCHEDULE})
        and not attempts
        and sum(r["cost_nusd"] for r in results) == state["spent"],
        "Trial skew",
    )
    return rows, results, state


def portable(bundle, record, regrade=None):
    require(
        set(bundle) == {"registration", "entries", "completed", "activation", "confirmation"}
        and bundle["registration"] == digest(record),
        "Wrong archive",
    )
    confirmation = bundle["confirmation"]
    commit = confirmation["commit"]
    activation = bundle["activation"]
    parent = activation["payload"]["parent"]
    from .provider import activation as consumed

    public = record["identity"]["public"]
    claim.verify(activation, public, consumed(parent, record, commit))
    marker = confirmation["marker"]
    claim.verify(
        marker,
        public,
        dict(
            parent=parent, registration=digest(record), instance=marker["payload"]["instance"]
        ),
    )
    rows, results, state = verify_all(bundle["entries"], record, commit, regrade)
    claim.verify(
        bundle["completed"],
        public,
        dict(
            registration=digest(record),
            commit=commit,
            state=state,
            entries=digest(bundle["entries"]),
        ),
    )
    return rows, results, state


def export(batch, record, key):
    confirmation = read(batch / "confirmed")
    entries = []
    book = ledger.Journal(batch / "leases", "official")
    require(
        len(book.rows)
        == len(list((batch / "signed").iterdir()))
        == len(list((batch / "relay").iterdir())),
        "Unaccounted position",
    )
    for row in book.rows:
        number = str(row["attempt"])
        sig = read(batch / "signed" / number)
        proofs = {p.name: read(p) for p in (batch / "relay" / number).iterdir()}
        entries.append(dict(receipt=row, proofs=proofs, **sig))
    completed = claim.signed(
        dict(
            registration=digest(record),
            commit=confirmation["commit"],
            state=book.state,
            entries=digest(entries),
        ),
        key,
    )
    bundle = dict(
        registration=digest(record),
        entries=entries,
        completed=completed,
        confirmation=confirmation,
        activation=read(batch / "activation"),
    )
    portable(bundle, record)
    save(batch / "receipts.json", bundle)
    return read(batch / "receipts.json")
