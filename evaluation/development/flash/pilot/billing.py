"""Single-flight, write-ahead spending guard. Charges are integer billionths of a USD."""

import json
import os
import time
from datetime import UTC, datetime

from .tasks import MAX_OUTPUT, MAX_REQUESTS, SESSION_SECONDS, encode, tasks

USD = 1_000_000_000
LIMIT = 10 * USD
MAX_SESSIONS = 72
MAX_INPUT = 1_048_576
RESERVE_PER_REQUEST = 300 * MAX_INPUT + 1_200 * 393_216
SESSION_RESERVE = MAX_REQUESTS * RESERVE_PER_REQUEST
SLOTS = tuple(q.id + "-" + arm for q in tasks() for arm in q.order)
MODELS = {"deepseek-flash", "deepseek-v4.1-flash", "deepseek-v4.1-flash-1214"}


def price(usage):
    if (
        not {"input_tokens", "output_tokens"} <= usage.keys()
        or usage.keys()
        - {
            "input_tokens",
            "output_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
        }
        or not all(type(n) is int and n >= 0 for n in usage.values())
    ):
        raise ValueError("Incomplete usage")
    hit = usage.get("cache_read_input_tokens", 0)
    fresh = usage["input_tokens"] + usage.get("cache_creation_input_tokens", 0)
    out = usage["output_tokens"]
    if not 0 < fresh + hit <= MAX_INPUT or out > MAX_OUTPUT:
        raise ValueError("Unexpected usage")
    return fresh * 300 + hit * 6 + out * 1200


def estimate(utc, cap):
    if utc.tzinfo != UTC:
        raise ValueError("Use a UTC request timestamp")
    # Weekdays conservatively treat holidays within these windows as peak.
    peak = utc.weekday() < 5 and (1 <= utc.hour < 4 or 6 <= utc.hour < 10)
    return cap if peak else cap // 2


def measured(events):
    pending = None
    calls = []
    for current in events:
        if current["type"] == "request":
            if (
                pending is not None
                or current["n"] != len(calls) + 1
                or len(calls) >= MAX_REQUESTS
                or current["kind"] not in {"main", "compaction"}
                or (not calls and current["kind"] != "main")
            ):
                raise ValueError("Request mismatch")
            pending = current
        elif current["type"] == "settled":
            if (
                not pending
                or current["n"] != pending["n"]
                or current["status"] != 200
                or current["model"].lower() not in MODELS
            ):
                raise ValueError("Settlement mismatch")
            utc = datetime.fromtimestamp(pending["begin"] / 1000, tz=UTC)
            cap = price(current["usage"])
            calls.append(
                dict(
                    kind=pending["kind"],
                    number=current["n"],
                    model=current["model"],
                    start_utc=utc.isoformat(),
                    wait_ms=current["elapsed"],
                    bytes=pending["bytes"],
                    recall_bytes=pending["recall"],
                    tool_bytes=pending["carried"],
                    stop=current["why"],
                    tokens=current["usage"],
                    peak_nusd=cap,
                    estimate_nusd=estimate(utc, cap),
                )
            )
            pending = None
        elif current["type"] == "unsettled":
            raise ValueError("Lost usage")
    if pending or not calls:
        raise ValueError("No final usage")
    return calls


def store(path, entry):
    with path.with_suffix(".new").open("x") as handle:
        handle.write(encode(entry) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(path.with_suffix(".new"), path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Journal:
    """A new run owns one exclusive empty directory. No recovery/retry of a started session."""

    def __init__(self, folder):
        folder.mkdir(mode=0o700, parents=False, exist_ok=False)
        self.folder = folder
        self.used = 0
        self.started = 0
        self.pending = None
        self.stopped = False

    def reserve(self, slot):
        if (
            self.stopped
            or self.pending is not None
            or self.started >= MAX_SESSIONS
            or SLOTS[self.started] != slot
            or self.used + SESSION_RESERVE > LIMIT
        ):
            raise PermissionError("Budget, order or single-flight limit")
        now = int(time.time() * 1000)
        self.pending = self.folder / (slot + ".json")
        if self.pending.exists():
            raise PermissionError("A task cannot be repeated")
        self.started += 1
        self.used += SESSION_RESERVE
        store(
            self.pending,
            dict(
                slot=slot,
                open=True,
                attempt=self.started,
                held=SESSION_RESERVE,
                deadline=now + SESSION_SECONDS * 1000,
            ),
        )
        return self.pending

    def settle(self, row, events):
        if not self.pending or self.stopped:
            raise PermissionError("No outstanding session")
        active = json.loads(self.pending.read_bytes())
        if not active["open"] or row["slot"] != active["slot"]:
            raise PermissionError("Wrong session")
        try:
            calls = measured(events)
        except ValueError:
            self.stopped = True
            store(
                self.pending,
                dict(
                    **row,
                    open=False,
                    held=SESSION_RESERVE,
                    accounted=False,
                    reason="unsettled",
                    observed_events=events,
                ),
            )
            return
        cost = sum(r["peak_nusd"] for r in calls)
        if cost > SESSION_RESERVE:
            raise ValueError("Reservation invariant")
        self.stopped = bool(
            row["false_release"]
            or row["hard_violation"]
            or row["overflow"]
            or any(e["type"] == "halt" and e["reason"] != "request_limit" for e in events)
        )
        store(
            self.pending,
            dict(
                **row,
                open=False,
                held=cost,
                accounted=True,
                calls=calls,
                estimate_nusd=sum(r["estimate_nusd"] for r in calls),
            ),
        )
        self.used -= SESSION_RESERVE - cost
        self.pending = None
