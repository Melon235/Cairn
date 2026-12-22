"""Verify the transition from eight-call holds to per-request holds. No network access."""

import json
from collections import Counter

from ..pilot.billing import measured
from ..pilot.tasks import encode, sha
from .accounting import REVIEW, prior, reconcile, unanswered
from .analysis import require
from .ledger import LIMIT, RESERVE_PER_REQUEST, SCHEDULE
from .review_stop import denial, input_rows
from .tasks import HERE

COMPLETION = "e298748c4443e527dbd2ab3d405aa645a2c598782a026e387665b035514379ed"
PREFIX_HASH = "98e2f0dcd339c251233d649d220488d09f651fda64cdb627336d473c0d0980cc"
PREFIX_PROOFS = "22d761c35b3ff40d661cc77d594281469fec9991303bf34683881bd365b953da"
STARTS = 119
RETRIES = 11
PREFIX = 65
CAP = RESERVE_PER_REQUEST


def reviewed(items):
    prior(items)
    require(sha(encode(items[:PREFIX])) == PREFIX_HASH)
    result = reconcile(items[:64], partial=True)
    last = items[64]
    require(
        result["completed"] == 60
        and result["settled_requests"] == 272
        and result["known_peak_nusd"] == 57_242_880
        and result["retried"] == ["M18-B", "M19-A", "M19-B", "M20-B"]
        and last["slot"] == last["planned"] == "M21-G"
        and not last["open"]
        and not last["accounted"]
        and unanswered(last["events"])
    )
    result["starts"] += 1
    result["attempted_requests"] += 1
    result["retry_due"] = True
    result["lost"].append(last["slot"])
    result["unknown_cap_nusd"] += CAP
    result["upper_nusd"] += CAP
    require(result["upper_nusd"] == 3_989_402_880)
    return result


def verify_prefix(folder):
    items = input_rows(folder)
    require(len(items) == PREFIX and not list(folder.glob("*.new")))
    prior_state = reviewed(items)
    require(
        json.loads((folder / "protocol.json").read_bytes())
        == json.loads((HERE / "protocol.json").read_bytes())
    )
    for k, digest in (("continuation", REVIEW), ("completion", COMPLETION)):
        sources = json.loads((folder / k / "sources.json").read_bytes())
        require(sha(encode(sources)) == digest)
        require(all(sha((HERE / name).read_bytes()) == v for name, v in sources.items()))
    hashes = {p.stem: sha(p.read_bytes()) for p in (folder / "proof").glob("*.json")}
    require(sha(encode(hashes)) == PREFIX_PROOFS)
    for r in items:
        if r["accounted"]:
            proof = json.loads((folder / "proof" / (r["slot"] + ".json")).read_bytes())
            require(measured(proof["events"]) == r["calls"])
            if r["stop"]:
                denial(r, proof)
    return prior_state


def reserved(previous, calls):
    """Require one prior durable full-cap reservation per attempted HTTP call."""
    stream = []
    for i in range(1, (len(calls) if calls else 1) + 1):
        require(previous + CAP <= LIMIT)
        stream.append(dict(n=i, reserve=CAP, ceiling=previous + CAP))
        if calls:
            charge = calls[i - 1]["peak_nusd"]
            require(0 < charge <= CAP)
            stream.append(dict(n=i, charge=charge))
            previous += charge
    return stream


def meter(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def final_bill(items, *, partial=False):
    state = reviewed(items)
    require(PREFIX <= len(items) <= STARTS)
    for row in items[PREFIX:]:
        due = state["retry_due"]
        require(state["completed"] < len(SCHEDULE))
        slot = SCHEDULE[state["completed"]]
        require(
            row["planned"] == slot
            and row["slot"] == slot + ("-retry" if due else "")
            and not row["open"]
            and row["attempt"] == state["starts"] + 1
            and row["elapsed_ms"] > 0
            and row["previous_nusd"] == state["upper_nusd"]
        )
        if due:
            state["retried"].append(slot)
            require(len(state["retried"]) <= RETRIES and state["retried"] == state["lost"])
        calls = row.get("calls")
        check = reserved(state["upper_nusd"], calls)
        require(row["meter"] == check)
        maximum = max(e["ceiling"] for e in check if "ceiling" in e)
        state["peak_held_nusd"] = max(state["peak_held_nusd"], maximum)
        if row["accounted"]:
            require(
                1 <= len(calls) <= 8
                and row["held"] == sum(c["peak_nusd"] for c in calls)
                and row["estimate_nusd"] == sum(c["estimate_nusd"] for c in calls)
            )
            state["completed"] += 1
            state["retry_due"] = False
            state["settled_requests"] += len(calls)
            state["known_peak_nusd"] += row["held"]
            state["known_estimate_nusd"] += row["estimate_nusd"]
        else:
            require(
                not due
                and not calls
                and "assessment" not in row
                and len(state["lost"]) < RETRIES
                and row["reason"] == "first_unanswered"
                and row["held"] == CAP
                and unanswered(row["events"])
            )
            state["unknown_cap_nusd"] += CAP
            state["lost"].append(slot)
            state["retry_due"] = True
        state["upper_nusd"] += row["held"]
        state["attempted_requests"] += len(calls or [None])
        state["starts"] += 1
    require(partial or (state["completed"] == 108 and not state["retry_due"]))
    require(
        state["upper_nusd"] == state["known_peak_nusd"] + state["unknown_cap_nusd"] <= LIMIT
    )
    state["models"] = dict(Counter(c["model"] for r in items for c in r.get("calls", [])))
    return state
