"""Reconcile a new trial. No shared credit with previous trials or implicit retries."""

import json
import re
import time
from datetime import UTC, datetime

from ...pilot.billing import LIMIT, MODELS, RESERVE_PER_REQUEST, estimate, price, store
from ..study import plan
from .base import digest, encode

SCHEDULE = tuple(plan())
CAP = RESERVE_PER_REQUEST
RETRIES = 6
STARTS = 72 + RETRIES
ZERO = "0" * 64
RUN_KEY = "00a26cca62f85a11c2c2753e74fa7baad5e01704735c6d50f2dff18a9a5be485"
COMMON = ("catalog", "read", "write", "edit", "run_checks")


def require(value, why):
    if not value:
        raise ValueError(why)


def name(slot):
    return f"{slot['feature']}-{slot['stage']}-{slot['arm']}"


def tools(arm):
    return sorted(
        [
            *COMMON,
            *(["cairn_read"] if arm != "N" else []),
            *(["cairn_verify"] if arm == "B" else []),
        ]
    )


def integer(value, low=0):
    return type(value) is int and value >= low


def inspect(raw, arm, previous):
    """Reconstruct all per-send reservations independently of the JS transport."""
    require(integer(previous) and previous + CAP <= LIMIT, "Insufficient headroom")
    due = None
    known = offpeak = output = 0
    lost = False
    requests = []
    wire = []
    seen = raw["events"]
    reasons = [x["reason"] for x in seen if x["type"] == "halt"]
    first = (
        len(seen) == 3
        and [x["type"] for x in seen] == ["request", "unsettled", "halt"]
        and seen[1]["n"] == 1
        and seen[1]["status"] == 0
        and reasons == ["transport"]
        and not seen[0]["delivered"]
        and not raw["output"]
    )
    require(first or reasons in ([], ["quota"]), "Unreconciled transport or policy failure")
    require(integer(raw["elapsed_ms"], 1) and integer(raw["setup_ms"]), "Missing measurements")
    require(raw["recall"] == (arm != "N"), "Wrong memory arm")
    require(
        (arm == "B" or not (raw["assessments"] or raw["reviews"]))
        and (arm != "N" or raw["index"] is None),
        "Wrong assessment arm",
    )
    for event in seen:
        kind = event["type"]
        if kind == "request":
            n = len(requests) + 1
            require(
                due is None
                and event["kind"] == "main"
                and integer(event["n"], 1)
                and event["n"] == n
                and n <= 24
                and output + 2048 <= 24576
                and integer(event["begin"], 1)
                and 0 < event["bytes"] <= 131072
                and sorted(event["tools"]) == tools(arm)
                and (arm != "N" or event["recall"] == 0)
                and (n != 1 or bool(event["recall"]) == (arm != "N")),
                "Unauthorized request",
            )
            ceiling = previous + known + CAP
            require(ceiling <= LIMIT, "Over budget")
            due = event
            wire.append(dict(n=n, reserve=CAP, ceiling=ceiling))
            requests.append(event)
        elif kind == "settled":
            require(
                due
                and integer(event["n"], 1)
                and event["n"] == due["n"]
                and event["status"] == 200
                and event["model"].lower() in MODELS
                and integer(event["elapsed"])
                and event["why"]
                in ("end_turn", "stop_sequence", "max_tokens", "tool_use", "refusal"),
                "Invalid settlement",
            )
            charge = price(event["usage"])
            output += event["usage"]["output_tokens"]
            known += charge
            offpeak += estimate(datetime.fromtimestamp(due["begin"] / 1000, tz=UTC), charge)
            wire.append(dict(n=event["n"], charge=charge))
            due = None
        elif kind == "unsettled":
            require(first and due, "Unknown usage outside authorized first request")
            lost = True
        elif kind == "halt":
            require(event is seen[-1], "Post-stop activity")
        elif kind == "denied":
            require(event["tool"] in tools(arm), "Unexpected tool")
        elif kind in ("tool_time", "result"):
            require(event["name"] in tools(arm) and not due, "Unexpected tool execution")
        else:
            raise ValueError("Unknown telemetry")
    require(bool(requests) and (due is None or lost), "Outstanding request")
    require(encode(wire) == encode(raw["meter"]), "Missing or mismatched reservation")
    return dict(
        known_nusd=known,
        estimate_nusd=offpeak,
        unknown_nusd=CAP if lost else 0,
        cost_nusd=known + (CAP if lost else 0),
        requests=len(requests),
        lost=lost,
        maximum_nusd=max(x.get("ceiling", 0) for x in wire),
    )


def check_position(index, attempt, extras, retry, previous):
    require(
        index < len(SCHEDULE)
        and attempt <= STARTS
        and extras + int(retry) <= RETRIES
        and attempt == index + extras + int(retry) + 1
        and previous + CAP <= LIMIT,
        "No authorized start",
    )
    return name(SCHEDULE[index]) + ("-retry" if retry else "")


def reconcile(rows, *, complete=False):
    index = extras = previous = 0
    retry = False
    chain = ZERO
    contracts = {}
    for i, row in enumerate(rows, 1):
        key = check_position(index, i, extras, retry, previous)
        entry = SCHEDULE[index]
        require(
            row["slot"] == key
            and row["attempt"] == i
            and row["prior"] == chain
            and row["previous_nusd"] == previous
            and row["open"] is False
            and row["transport"] in ("official", "loopback")
            and row["position"] == index + 1
            and re.fullmatch("[a-f0-9]{64}", row["contract"]),
            "Ledger order or chain",
        )
        require(
            contracts.setdefault((entry["feature"], entry["stage"]), row["contract"])
            == row["contract"],
            "Different contract inside triplet",
        )
        bill = inspect(row["raw"], entry["arm"], previous)
        require(
            encode(bill) == encode(row["bill"]) and row["held"] == bill["cost_nusd"],
            "Wrong charge",
        )
        chain = digest(row)
        previous += bill["cost_nusd"]
        if bill["lost"]:
            require(
                not retry and extras < RETRIES and row.get("grade") is None,
                "Unapproved further retry",
            )
            retry = True
        else:
            extras += int(retry)
            retry = False
            index += 1
    if complete:
        require(index == 72 and not retry, "Incomplete trial")
    return dict(done=index, extras=extras, retry=retry, spent=previous, chain=chain)


class Journal:
    """Exclusive, ordered files. Reopening an in-flight slot is forbidden."""

    def __init__(self, folder, transport):
        folder.mkdir(mode=0o700, exist_ok=True)
        require(transport in {"official", "loopback"}, "Unknown transport")
        self.folder = folder
        self.transport = transport
        self.rows = []
        self.pending = None
        for i, p in enumerate(sorted(folder.iterdir()), 1):
            require(
                p.name == f"{i:03d}.json" and p.is_file() and not p.is_symlink(),
                "Unknown lease",
            )
            row = json.loads(p.read_bytes())
            require(row["transport"] == transport and row["open"] is False, "Outstanding lease")
            self.rows.append(row)
        self.state = reconcile(self.rows)

    def reserve(self, contract):
        require(
            self.pending is None and re.fullmatch("[a-f0-9]{64}", contract),
            "Lease already pending",
        )
        s = self.state
        attempt = len(self.rows) + 1
        key = check_position(s["done"], attempt, s["extras"], s["retry"], s["spent"])
        if s["retry"]:
            require(contract == self.rows[-1]["contract"], "Changed retry")
        lease = dict(
            slot=key,
            position=s["done"] + 1,
            attempt=attempt,
            transport=self.transport,
            open=True,
            previous_nusd=s["spent"],
            held=CAP,
            deadline=time.time_ns() // 1_000_000 + 1200000,
            prior=s["chain"],
            contract=contract,
        )
        path = self.folder / f"{attempt:03d}.json"
        # O_EXCL and fsync before any host may send. A crash is fail-closed.
        with path.open("x"):
            pass
        store(path, lease)
        self.pending = (path, lease)
        return path

    def settle(self, raw, grade):
        path, lease = self.pending
        require(json.loads(path.read_bytes()) == lease, "Lease replaced")
        entry = SCHEDULE[lease["position"] - 1]
        bill = inspect(raw, entry["arm"], lease["previous_nusd"])
        require(bill["lost"] == (grade is None), "Missing delivery")
        row = {
            **lease,
            "open": False,
            "held": bill["cost_nusd"],
            "bill": bill,
            "raw": raw,
            "grade": grade,
        }
        store(path, row)
        self.rows.append(row)
        self.state = reconcile(self.rows)
        self.pending = None
        return row
