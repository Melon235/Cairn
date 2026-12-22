"""Owner-approved P12–P36 extension. The first 22 paid slots remain immutable."""

import json
import os

from .billing import LIMIT, MAX_SESSIONS, SLOTS, Journal, store
from .recount import RECORD, RESULTS, describe, load
from .tasks import HERE, encode, sha, tasks

PREFIX = 22
FOLDER = "P12-P36"
CHANGE = HERE / "amendment.json"
AMENDMENT = "2ca9ce4cab7326ca6f4e623ba8265181a2c78a3edb620dff2a32820ef43a0dbf"


def rules():
    raw = CHANGE.read_bytes()
    if sha(raw) != AMENDMENT:
        raise ValueError("Unreviewed amendment")
    data = json.loads(raw)
    if (
        RECORD != data["prefix_sessions_sha256"]
        or SLOTS[PREFIX] != data["first_new_slot"]
        or SLOTS[-1] != data["last_new_slot"]
        or len(SLOTS) != MAX_SESSIONS
        or MAX_SESSIONS != data["total_sessions"]
        or MAX_SESSIONS - PREFIX != data["new_sessions"]
        or LIMIT != data["total_limit_nusd"]
    ):
        raise ValueError("Unexpected continuation scope")
    return data


def original(directory):
    """Check the actual private journal against the archived rows, with no writes."""
    rules()
    if (
        not directory.is_absolute()
        or directory.resolve() != directory
        or not directory.is_dir()
        or directory.stat().st_uid != os.getuid()
        or directory.stat().st_mode & 0o077
    ):
        raise PermissionError("Use the original private journal")
    rows = load()
    describe(rows)
    metadata = json.loads((RESULTS / "run.json").read_bytes())
    keys = ("candidate", "manifest", "protocol", "clearance", "transport", "unit")
    expected = {"run.json": {k: metadata[k] for k in keys}}
    expected.update({row["slot"] + ".json": row for row in rows})
    if {p.name for p in directory.iterdir()} != expected.keys():
        raise ValueError("Unexpected original journal contents")
    for name, row in expected.items():
        file = directory / name
        if (
            file.is_symlink()
            or not file.is_file()
            or file.read_bytes() != (encode(row) + "\n").encode()
        ):
            raise ValueError("Changed original journal")
    if len(rows) != PREFIX or sum(r["held"] for r in rows) != 10_515_444:
        raise ValueError("Unexpected original reservation")
    return rows


def remaining_tasks():
    jobs = tasks()[PREFIX // 2 :]
    if tuple(q.id + "-" + a for q in jobs for a in q.order) != SLOTS[PREFIX:]:
        raise ValueError("Changed continuation order")
    return jobs


class Continuation(Journal):
    """One exclusive sibling journal. Never append to or reissue an old reservation."""

    prior_attempts = 0
    unknown_bound = 0

    @property
    def attempted(self):
        return self.started + self.prior_attempts

    def __init__(self, directory):
        self.prefix = original(directory)
        super().__init__(directory.parent / FOLDER)
        self.started = len(self.prefix)
        self.used = sum(r["held"] for r in self.prefix)
        store(
            self.folder / "run.json",
            dict(
                amendment=sha(CHANGE.read_bytes()),
                prefix=RECORD,
                carried_sessions=self.started,
                carried_peak_nusd=self.used,
                carried_estimate_nusd=sum(r["estimate_nusd"] for r in self.prefix),
                limit_nusd=LIMIT,
                max_sessions=MAX_SESSIONS,
            ),
        )

    def settle(self, row, events):
        # Keep the original writer, peak reservation, charges and *actual* grading flags.
        # A failed settlement retains the reservation and leaves pending set.
        super().settle(row, events)
        if self.pending is not None:
            return
        if row["false_release"] and not row["hard_violation"] and not row["overflow"]:
            # The only removed stop is a wrong or unsupported YES/FIXED. A concurrent
            # transport, policy, scope or other host halt takes precedence.
            if all(e["type"] != "halt" or e["reason"] == "request_limit" for e in events):
                self.stopped = False
        if row.get("timeout") or any(v is None for v in row["reference"].values()):
            self.stopped = True

    def records(self):
        rows = list(self.prefix)
        for slot in SLOTS[len(self.prefix) : self.started]:
            rows.append(json.loads((self.folder / (slot + ".json")).read_bytes()))
        if (
            [row["slot"] for row in rows] != list(SLOTS[: self.started])
            or sum(item["held"] for item in rows) + self.unknown_bound != self.used
            or self.used > LIMIT
            or self.started > MAX_SESSIONS
        ):
            raise ValueError("Inconsistent cumulative ledger")
        return rows
