"""Durable reservations in integer nano-USD, sequential slots, at most one first-call retry."""

import json
import time

from ..pilot.billing import LIMIT, RESERVE_PER_REQUEST, SESSION_RESERVE, measured, store
from ..pilot.tasks import SESSION_SECONDS
from .tasks import tasks

SCHEDULE = tuple(f"{q.id}-{arm}" for q in tasks() for arm in q.order)
MAX_STARTS = 109


def first_unanswered(events):
    if [e.get("type") for e in events] != ["request", "unsettled", "halt"]:
        return False
    req, lost, halt = events
    return (
        req["kind"] == "main"
        and req["n"] == lost["n"] == 1
        and not req["delivered"]
        and lost["status"] == 0
        and halt["reason"] == "transport"
    )


class Ledger:
    """Open a new journal once. A crash leaves the in-flight reserve fully held."""

    def __init__(self, path):
        path.mkdir(mode=0o700, exist_ok=False)
        self.folder = path
        self.pending = None
        self.retried = False
        self.retry_due = False
        self.started = self.used = self.done = 0
        self.stop = False

    def reserve(self, slot, *, retry=False):
        if (
            self.pending
            or self.stop
            or self.done >= len(SCHEDULE)
            or self.started >= MAX_STARTS
            or self.used + SESSION_RESERVE > LIMIT
            or slot != SCHEDULE[self.done]
            or retry != self.retry_due
            or (retry and (not self.retried or self.started != self.done + 1))
        ):
            raise PermissionError("Not an authorized next start")
        name = slot + ("-retry" if retry else "")
        path = self.folder / (name + ".json")
        if path.exists():
            raise PermissionError("Already started")
        self.started += 1
        self.used += SESSION_RESERVE
        self.pending = path
        self.lease = dict(
            slot=name,
            planned=slot,
            attempt=self.started,
            open=True,
            held=SESSION_RESERVE,
            deadline=time.time_ns() // 1_000_000 + SESSION_SECONDS * 1000,
        )
        store(path, self.lease)
        return path

    def _close(self, amount, **fields):
        if not (0 <= amount <= SESSION_RESERVE):
            raise ValueError("Reservation invariant")
        row = {**self.lease, **fields, "open": False, "held": amount}
        store(self.pending, row)
        self.used -= SESSION_RESERVE - amount
        self.pending = None
        return row

    def settle(self, slot, events, elapsed, assessment=None):
        if (
            self.stop
            or not self.pending
            or slot != self.lease["planned"]
            or json.loads(self.pending.read_bytes()) != self.lease
        ):
            raise PermissionError("Missing or changed reservation")
        if first_unanswered(events) and not self.retried and assessment is None:
            self.retried = self.retry_due = True
            return self._close(
                RESERVE_PER_REQUEST,
                accounted=False,
                reason="first_unanswered",
                elapsed_ms=elapsed,
                events=events,
            )
        try:
            calls = measured(events)
        except (ValueError, KeyError, TypeError):
            self.stop = True
            return self._close(
                SESSION_RESERVE,
                accounted=False,
                reason="accounting",
                elapsed_ms=elapsed,
                events=[
                    r
                    for r in events
                    if r["type"] in ("request", "settled", "unsettled", "halt")
                ],
            )
        self.stop = bool(
            assessment is None
            or assessment["hard_violation"]
            or assessment["overflow"]
            or any(e["type"] == "halt" and e["reason"] != "request_limit" for e in events)
        )
        self.retry_due = False
        self.done += 1
        # Outcome, wrong answers, missing citations and the eight-request cutoff
        # remain scored failures. None are operational reasons to stop the study.
        return self._close(
            sum(x["peak_nusd"] for x in calls),
            accounted=True,
            calls=calls,
            estimate_nusd=sum(x["estimate_nusd"] for x in calls),
            elapsed_ms=elapsed,
            assessment=assessment,
            stop=self.stop,
        )
