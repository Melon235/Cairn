"""Trusted signer and serialized journal. No provider credential in this process."""

import os
import time

from cloud.codex.p15 import claim, gate, identity
from evaluation.development.flash.construction.trial import ledger, recount, runner, tickets
from evaluation.development.flash.construction.trial.base import digest, tree_hash
from evaluation.development.flash.construction.trial.ledger import require

from . import admission, audit, isolate, provider, registry
from .common import read, receive, save, send


def progress(event, **numbers):
    print(event, *(f"{k}={v}" for k, v in numbers.items()), flush=True)


def verify_local(folder, book):
    check = ledger.Journal(folder / "leases", "official")
    require(check.rows == book.rows and check.state == book.state, "Stale journal")


def run(stream, root, parent, record, key):
    require(
        not {
            "DEEPSEEK_API_KEY",
            "OPENAI_API_KEY",
            "DEEPSEEK_BASE_URL",
            "CAIRN_DSN",
            "YARD_SPEC",
            "GITHUB_ACTIONS",
            "NODE_OPTIONS",
            "DSH_HOME",
        }
        & os.environ.keys(),
        "Host overrides",
    )
    registry.check(record)
    with isolate.coordinator() as (ipc, worker):
        progress("READY")
        registry.check(record)
        with admission.start(root, parent, record, key) as (folder, commit):
            activation = claim.signed(provider.activation(parent, record, commit), key)
            save(folder / "activation", activation)
            send(activation, stream)
            require(receive(stream) == "READY", "Egress not ready")
            progress("CLAIMED", commit=commit)
            for name in ("signed", "relay"):
                (folder / name).mkdir(mode=0o700)
            book = ledger.Journal(folder / "leases", "official")
            identity.sync(folder)
            snapshots = runner.chains()
            while book.state["done"] < len(ledger.SCHEDULE):
                index = book.state["done"]
                attempt = len(book.rows) + 1
                status = book.state
                name = ledger.check_position(
                    index, attempt, status["extras"], status["retry"], status["spent"]
                )
                slot = ledger.SCHEDULE[index]
                chain = snapshots[slot["feature"], slot["arm"]]
                contract = registry.binding(record, slot)
                before = tree_hash(chain[-1])
                progress(
                    "PREPARE", position=index + 1, attempt=attempt, upper_nusd=status["spent"]
                )
                start = time.monotonic()
                send(
                    dict(
                        slot=slot,
                        name=name,
                        contract=contract,
                        before=before,
                        registration=digest(record),
                    ),
                    worker.stdin,
                )
                require(receive(worker.stdout) == "PREPARED", "Preparation failed")
                registry.check(record)
                verify_local(folder, book)
                path = book.reserve(contract)
                lease = read(path)
                require(lease == book.pending[1] and lease["slot"] == name, "Lease mismatch")
                transport = provider.Egress(stream)
                prompt = tickets.prompt(slot["feature"], slot["stage"])
                relay = gate.Gate(
                    folder / "relay" / str(attempt),
                    key,
                    lease,
                    slot,
                    prompt,
                    contract,
                    transport,
                )
                transport.relay = relay
                with gate.channel(relay, ipc / "messages"):
                    send(dict(lease=lease, reference=digest(relay.grant)), worker.stdin)
                    raw = receive(worker.stdout)
                if transport.status not in (None, 200):
                    progress("HALT_HTTP", status=int(transport.status))
                    raise ValueError("Non-success HTTP")
                bill = relay.reconcile(raw)
                require(
                    raw["prior"] == before and not raw["timeout"],
                    "Interrupted or stale session",
                )
                send("lost" if bill["lost"] else "grade", worker.stdin)
                result = receive(worker.stdout)
                grade, patch = result["grade"], result["patch"]
                if not bill["lost"]:
                    raw["patch"] = digest(patch)
                raw["wall_ms"] = round((time.monotonic() - start) * 1000)
                row = book.settle(raw, grade)
                require(row["bill"] == bill, "Independent bill mismatch")
                if grade is not None:
                    recount.verify_grade(slot, raw, grade)
                    chain.append(runner.restore(row, slot, chain[-1], patch))
                else:
                    require(patch is None, "Unexpected patch")
                proofs = {p.name: read(p) for p in relay.folder.iterdir()}
                signature = claim.signed(
                    dict(
                        registration=digest(record),
                        marker=commit,
                        row=digest(row),
                        proofs=digest(proofs),
                        patch=digest(patch),
                    ),
                    key,
                )
                entry = dict(receipt=row, proofs=proofs, signature=signature, patch=patch)
                audit.verify_entry(entry, record, commit)
                save(folder / "signed" / str(attempt), dict(signature=signature, patch=patch))
                progress(
                    "UNANSWERED" if bill["lost"] else "SETTLED",
                    done=book.state["done"],
                    attempt=attempt,
                    requests=bill["requests"],
                    upper_nusd=book.state["spent"],
                )
            send("finish", stream)
            require(receive(stream) == "CLOSED", "Endpoint not closed")
            verify_local(folder, book)
            bundle = audit.export(folder, record, key)
    progress("CLEAN")
    return bundle
