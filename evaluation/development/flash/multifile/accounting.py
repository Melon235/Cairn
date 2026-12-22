"""Reconcile every real start under the revised authorization without rewriting the journal."""

import json
from collections import Counter

from ..pilot.billing import measured
from ..pilot.tasks import encode, sha
from .analysis import require
from .ledger import LIMIT, RESERVE_PER_REQUEST, SCHEDULE, SESSION_RESERVE, first_unanswered
from .review_stop import denial, input_rows, sealed
from .tasks import HERE

RETRIES = 4
STARTS = len(SCHEDULE) + RETRIES
BEFORE = 56
PREVIOUS = "8bd974a010114c55985600043053a7c43c9509d20f21c79815755c21ec52133c"
BEFORE_PROOF = "981d8636cc6d3eb46d66a58d48b90dd0f86bbf9d3ff9ce2afcb76b96ea062f51"
REVIEW = "9f25f326948de16d033f23abc5bc663b349fa0870fe112814af5a3879e94ac87"


def unanswered(events):
    return (
        first_unanswered(events)
        and events[0]["carried"] == 0
        and events[0]["bytes"] > 0
        and events[0]["recall"] > 0
        and not any("usage" in x for x in events)
    )


def reconcile(items, *, partial=False):
    """Reserve at the full session bound for each attempt, then charge known or capped use."""
    require(len(items) <= STARTS)
    started = done = amount = maximum = 0
    retries, lost = [], []
    due = False
    for r in items:
        require(done < len(SCHEDULE))
        planned = SCHEDULE[done]
        started += 1
        require(
            r["attempt"] == started
            and not r["open"]
            and r["planned"] == planned
            and r["slot"] == planned + ("-retry" if due else "")
            and 0 < r["elapsed_ms"]
        )
        maximum = max(maximum, amount + SESSION_RESERVE)
        require(maximum <= LIMIT)
        if due:
            retries.append(planned)
            require(len(retries) <= RETRIES and retries == lost)
        if r["accounted"]:
            require(0 < r["held"] == sum(c["peak_nusd"] for c in r["calls"]) <= SESSION_RESERVE)
            amount += r["held"]
            due = False
            done += 1
            continue
        exception = r["attempt"] == BEFORE and planned == "M19-A"
        require(
            not due
            and len(lost) < RETRIES
            and unanswered(r["events"])
            and r["held"] == (SESSION_RESERVE if exception else RESERVE_PER_REQUEST)
            and r["reason"] == ("accounting" if exception else "first_unanswered")
            and "calls" not in r
            and "assessment" not in r
        )
        lost.append(planned)
        amount += RESERVE_PER_REQUEST
        due = True
    require(partial or (not due and done == len(SCHEDULE)))
    charges = [c for r in items for c in r.get("calls", [])]
    return dict(
        starts=started,
        completed=done,
        retry_due=due,
        retried=retries,
        attempted_requests=len(charges) + len(lost),
        settled_requests=len(charges),
        lost=lost,
        unknown_cap_nusd=len(lost) * RESERVE_PER_REQUEST,
        known_estimate_nusd=sum(r["estimate_nusd"] for r in items if r["accounted"]),
        known_peak_nusd=sum(c["peak_nusd"] for c in charges),
        peak_held_nusd=maximum,
        upper_nusd=amount,
        models=dict(Counter(c["model"] for c in charges)),
    )


def prior(items):
    sealed(items)
    prefix = items[:BEFORE]
    require(sha(encode(prefix)) == PREVIOUS)
    summary = reconcile(prefix, partial=True)
    require(
        summary["completed"] == 54
        and summary["starts"] == 56
        and summary["settled_requests"] == 245
        and summary["lost"] == ["M18-B", "M19-A"]
        and summary["retried"] == ["M18-B"]
        and summary["upper_nusd"] == 1_624_627_908
        and summary["retry_due"]
    )
    return summary


def stopped(folder):
    items = input_rows(folder)
    require(len(items) == BEFORE and not list(folder.glob("*.new")))
    summary = prior(items)
    require(
        json.loads((folder / "protocol.json").read_bytes())
        == json.loads((HERE / "protocol.json").read_bytes())
    )
    files = {p.stem: sha(p.read_bytes()) for p in (folder / "proof").glob("*.json")}
    require(sha(encode(files)) == BEFORE_PROOF)
    for r in items:
        if not r["accounted"]:
            continue
        proof = json.loads((folder / "proof" / (r["slot"] + ".json")).read_bytes())
        require(measured(proof["events"]) == r["calls"])
        if r["stop"]:
            denial(r, proof)
    return summary
