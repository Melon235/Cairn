"""Read-only forensic check of the one consumed P1.5 start. Never opens a signer."""

import fcntl
import json
import re

from cloud.codex.p15 import claim, gate, identity, tls
from cloud.codex.p15b import audit, provider
from cloud.codex.p15b.common import read
from cloud.codex.p15c import proof
from cloud.codex.p15d import checkpoint
from evaluation.development.flash.construction.trial import ledger, tickets
from evaluation.development.flash.construction.trial.base import digest, encode
from evaluation.development.flash.construction.trial.ledger import require
from evaluation.development.flash.pilot.billing import price

from .events import reason
from .history import History, contents, proofs

REVIEW = "e399990f4a59644a0c7327e2bc6dbe86c566dd04"
CERTIFICATE = "9a0c188df6cc633f326f7ea686245fca547b8aa44a1045d199fbfdd2ac913379"
START = "66968d68905c55b941860952915808a520847dc6"


def registration(root):
    record = proof.pinned(public_only=True)
    claim.git("merge-base", "--is-ancestor", START, "HEAD")
    checkpoint.additions(REVIEW, START, {claim.MARKER})
    require(
        proof.lineage(record, checkpoint.REVIEW)[1] == checkpoint.CERT
        and checkpoint.public(REVIEW, record) == CERTIFICATE,
        "Unrecognized chain",
    )
    public = record["identity"]["public"]
    marker = json.loads(claim.git("show", START + ":" + claim.MARKER))
    statement = read(root / "started")
    claim.verify(marker, public, statement)
    require(
        statement["registration"] == digest(record)
        and statement["parent"] == REVIEW
        and read(root / "batch/confirmed") == dict(commit=START, marker=marker),
        "Wrong start",
    )
    claim.verify(
        read(root / "batch/activation"), public, provider.activation(REVIEW, record, START)
    )
    return record


def verify_open(history, lease, wire):
    """There is no worker transcript. Do not invent one for ledger.inspect or retry."""
    slot = history.check_lease(lease)
    public = history.record["identity"]["public"]
    spec = dict(
        arm=slot["arm"],
        tools=ledger.tools(slot["arm"]),
        prompt=tickets.prompt(slot["feature"], slot["stage"]),
    )
    grant = wire["grant"]
    claim.verify(
        grant,
        public,
        dict(lease=digest(lease), route=tls.ENDPOINT, spec=digest(spec), version=gate.VERSION),
    )
    count = sum(name.endswith(".hold") for name in wire)
    require(
        1 <= count <= 24
        and set(wire)
        == {"grant"}
        | {f"{n}.{step}" for n in range(1, count + 1) for step in ("hold", "settled")},
        "Unmatched relay evidence",
    )
    spent = output = 0
    for n in range(1, count + 1):
        hold, settled = wire[f"{n}.hold"], wire[f"{n}.settled"]
        body, reply = hold["payload"]["body"], settled["payload"]
        ceiling = lease["previous_nusd"] + spent + ledger.CAP
        require(
            ceiling <= ledger.LIMIT
            and output + 2048 <= 24576
            and re.fullmatch("[0-9a-f]{64}", body)
            and re.fullmatch("[0-9a-f]{64}", reply["reply_sha256"]),
            "Wire bounds",
        )
        claim.verify(
            hold,
            public,
            dict(
                grant=digest(grant),
                n=n,
                step="hold",
                body=body,
                reserve=ledger.CAP,
                ceiling=ceiling,
            ),
        )
        charge = price(reply["usage"])
        require(
            charge <= ledger.CAP
            and reply["model"].lower() in ledger.MODELS
            and reply["why"] == "tool_use"
            and reply["usage"]["output_tokens"] <= 2048,
            "Unexpected reply",
        )
        claim.verify(
            settled,
            public,
            dict(
                grant=digest(grant),
                n=n,
                step="settled",
                charge=charge,
                **{k: reply[k] for k in ("reply_sha256", "model", "why", "usage")},
            ),
        )
        spent += charge
        output += reply["usage"]["output_tokens"]
    return dict(
        holds=count,
        tool_use=count,
        output_tokens=output,
        open_known_nusd=spent,
        held_nusd=lease["held"],
        last_ceiling_nusd=ceiling,
    )


def inspect(root):
    identity.check(root, directory=True)
    identity.check(root / "lock")
    with (root / "lock").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        batch = root / "batch"
        require(
            contents(batch) == {"leases", "signed", "relay", "activation", "confirmed"}
            and contents(batch / "leases") == {f"{i:03d}.json" for i in range(1, 39)}
            and contents(batch / "signed") == {str(i) for i in range(1, 38)}
            and contents(batch / "relay") == {str(i) for i in range(1, 39)},
            "Unexpected incident inventory",
        )
        history = History(registration(root), "official")
        for i in range(1, 38):
            row = read(batch / "leases" / f"{i:03d}.json")
            entry = dict(
                receipt=row,
                proofs=proofs(batch / "relay" / str(i)),
                **read(batch / "signed" / str(i)),
            )
            audit.verify_entry(entry, history.record, START)
            history.append(row, entry["patch"])
        lease = read(batch / "leases/038.json")
        current = verify_open(history, lease, proofs(batch / "relay/38"))
        requests = sum(row["bill"]["requests"] for row in history.rows)
        require(
            history.state["done"] == 37 and requests == 440 and current["holds"] == 10,
            "Incident changed",
        )
        return dict(
            state="FROZEN",
            launch="START_CONSUMED",
            closed=history.state["done"],
            closed_requests=requests,
            closed_nusd=history.state["spent"],
            position=lease["position"],
            attempt=lease["attempt"],
            slot=lease["slot"],
            last_proven="10.settled",
            next_hold=False,
            retry_allowed=False,
            recovery="NO_SIGNED_DELIVERY",
            **current,
        )


if __name__ == "__main__":
    try:
        print(encode(inspect(identity.ROOT)))
    except Exception as exc:
        print(encode(dict(state="UNVERIFIED", stage="inspect", reason=reason(exc))))
        raise SystemExit(1) from None
