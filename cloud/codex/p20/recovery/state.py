"""Offline lease and delivery state. Reuse the original trial's signed transition checks."""

from dataclasses import dataclass, replace

from cloud.codex.p15 import claim, gate
from cloud.codex.p18.journal import checked
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import digest
from evaluation.development.flash.construction.trial.ledger import require

from .virtual import ZERO

USAGE = dict(input_tokens=321, cache_read_input_tokens=512, output_tokens=40)
PRICE = ledger.price(USAGE)
LARGE = dict(input_tokens=1_000_000, cache_read_input_tokens=0, output_tokens=2048)
MAX_COST = ledger.price(LARGE)
REASONS = {"tool": "tool_use", "final": "end_turn", "charged": "tool_use", "filled": "end_turn"}


def usage(op):
    return LARGE if op in {"charged", "filled"} else USAGE


DOMAIN = "cairn-p20-isolated-guest-1"


def public(key):
    return key.public_key().public_bytes_raw().hex()


def intake_key(run, pending, n):
    return digest([DOMAIN, run, pending["attempt"], n])


@dataclass(frozen=True)
class Cursor:
    index: int = 0
    tip: str = ZERO
    head: dict | None = None
    actor: str = ""
    frozen: bool = False
    terminal: bool = False
    delivery: dict | None = None

    @property
    def state(self):
        return self.head["payload"]["state"]

    @property
    def pending(self):
        return self.state["pending"]

    @property
    def budget(self):
        s = self.state["ledger"]
        cost = s["spent"]
        p = self.pending
        if p is None:
            return cost, cost
        # Never add a charge to the reservation that already covered that charge.
        ceiling = p["requests"][-1][1] if p["requests"] else cost + ledger.CAP
        return cost + p["charged"], ceiling

    @property
    def recovery(self):
        if self.frozen:
            return "FROZEN"
        p = self.pending
        if not p:
            return "CLOSED" if self.state["closed"] else "READY"
        if p["decision"]:
            return "CLOSE_ONLY"
        if self.delivery:
            return "DECIDE_ONLY"
        return "ACTIVE"


def payload(cursor):
    p = cursor.pending
    require(
        p
        and cursor.terminal
        and not cursor.frozen
        and not cursor.delivery
        and p["requests"]
        and len(p["requests"]) == len(p["receipts"]),
        "Missing terminal",
    )
    return dict(
        domain=DOMAIN,
        run=cursor.state["run"],
        attempt=p["attempt"],
        terminal=cursor.tip,
        lease=p["lease"],
        receipts=digest(p["receipts"]),
        charge=p["charged"],
        outcome="NO_HTTP_USAGE_OR_TOOLS" if p["lost"] else "COMPLETED",
    )


def outcome(cursor):
    require(cursor.delivery is not None and not cursor.frozen, "No signed delivery")
    return digest([DOMAIN, "judged", cursor.delivery])


def event_for(cursor, op, issuer, run):
    """Data and metering are deterministic synthetic fixtures, never an external request."""
    if op == "start":
        require(cursor.head is None, "Already registered")
        return dict(action=op, issuer=public(issuer), run=run)
    state = cursor.state
    summary = state["ledger"]
    p = state["pending"]
    if op == "claim":
        return {"action": op}
    require(not cursor.frozen and cursor.actor, "Frozen or unclaimed")
    if op == "begin":
        require(not p and summary["done"] < len(ledger.SCHEDULE), "No new position")
        slot = ledger.SCHEDULE[summary["done"]]
        return dict(action=op, contract=digest([DOMAIN, run, slot["feature"], slot["stage"]]))
    require(p is not None, "No pending attempt")
    if op == "dispatch":
        require(
            not cursor.terminal and not cursor.delivery and not p["decision"],
            "Already finished",
        )
        n = len(p["requests"]) + 1
        lease = digest([DOMAIN, run, p["attempt"], state["generation"], cursor.actor])
        # The original checker verifies route and version metadata, not a live URL.
        # These disposable signatures cannot be submitted to the actual trial.
        spec = digest([DOMAIN, run, p["contract"]])
        ticket = claim.signed(
            dict(lease=lease, route=gate.ENDPOINT, spec=spec, version=gate.VERSION), issuer
        )
        return dict(
            action=op,
            lease=lease,
            grant=digest(ticket),
            body=intake_key(run, p, n),
            ceiling=summary["spent"] + p["charged"] + ledger.CAP,
            n=n,
            ticket=ticket,
        )
    if op in REASONS or op == "lost":
        info = dict(n=len(p["requests"]), grant=p["grant"])
        if op == "lost":
            require(
                info["n"] == 1
                and not p["receipts"]
                and not summary["retry"]
                and summary["extras"] < ledger.RETRIES,
                "No automatic recovery",
            )
            info.update(step="lost", upper=ledger.CAP)
        else:
            info.update(
                step="settled",
                usage=usage(op),
                charge=ledger.price(usage(op)),
                model="deepseek-flash",
                reply_sha256=digest([DOMAIN, "local", p["grant"], info["n"]]),
                why=REASONS[op],
            )
        return dict(action="receipt", proof=claim.signed(info, issuer))
    if op == "deliver":
        return claim.signed(payload(cursor), issuer)
    if op == "decision":
        return dict(action=op, record=outcome(cursor))
    require(op == "close" and p["decision"] == outcome(cursor), "Unreviewed close")
    return dict(
        action=op,
        decision=p["decision"],
        lost=p["lost"],
        cost=p["charged"],
        chain=digest([summary["chain"], cursor.delivery, p["decision"]]),
    )


def move(before, op, event, actor, record, key):
    """Reject an old owner even if it has the same role and disk as the current boot."""
    if op == "start":
        require(not actor and before.index == 0, "Invalid start")
    elif op == "claim":
        require(actor and actor != before.actor, "Repeated owner")
    else:
        require(before.actor and actor == before.actor and not before.frozen, "Lost lease")
    if op == "deliver":
        require(record is None, "Invalid delivery envelope")
        claim.verify(event, before.state["issuer"], payload(before))
        return replace(before, delivery=event)
    claim.verify(record, key, checked(before.head, event))
    if op in REASONS or op == "lost":
        require(event["action"] == "receipt", "Missing proof")
        proof = event["proof"]["payload"]
        require(
            proof["step"] == ("lost" if op == "lost" else "settled")
            and proof.get("why") == REASONS.get(op),
            "Wrong receipt",
        )
        if op == "lost":
            ledger_state = before.state["ledger"]
            require(
                proof["n"] == 1
                and not ledger_state["retry"]
                and ledger_state["extras"] < ledger.RETRIES,
                "Ineligible loss",
            )
        else:
            require(
                proof["usage"] == usage(op) and proof["model"] == "deepseek-flash",
                "Non-fixture",
            )
    else:
        require(event["action"] == op, "Operation changed")
    if op == "dispatch":
        p = before.pending
        require(
            not before.terminal
            and not before.delivery
            and event["body"] == intake_key(before.state["run"], p, len(p["requests"]) + 1),
            "Unregistered dispatch",
        )
    if op in {"decision", "close"}:
        require(
            event["record" if op == "decision" else "decision"] == outcome(before),
            "Wrong decision",
        )
    state = replace(before, head=record, actor=actor)
    if op == "claim" and before.pending and not before.delivery:
        state = replace(state, frozen=True)
    elif op in {"final", "lost", "filled"}:
        state = replace(state, terminal=True)
    elif op == "close":
        state = replace(state, delivery=None, terminal=False)
    amount, upper = state.budget
    require(0 <= amount <= upper <= ledger.LIMIT, "Wrong reserve")
    return state
