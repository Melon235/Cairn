"""One authorized P22-A retry, with its interrupted predecessor kept and fully bounded."""

import json

from . import amendment, recount, report
from .billing import (
    LIMIT,
    MAX_SESSIONS,
    RESERVE_PER_REQUEST,
    SESSION_RESERVE,
    SLOTS,
    Journal,
    store,
)
from .tasks import HERE, sha, tasks

ARCHIVE = HERE / "results/interruption"
RECOVERY = "a317ea7297e5e91992aec7caf6ccfdc8b105212a686854613140fb80548477c6"
FOLDER = "retry-P22-through-P36"
PAID_CAP = 73
STOP = 42


def interrupted():
    """Prove the sole failed attempt had just one outgoing request, never eight."""
    amendment.rules()
    meta = (ARCHIVE / "recovery.json").read_bytes()
    if sha(meta) != RECOVERY:
        raise ValueError("Unexpected retry authorization")
    config = json.loads(meta)
    if (
        PAID_CAP != MAX_SESSIONS + 1
        or config["new_session_cap"] != PAID_CAP
        or config["limit_nusd"] != LIMIT
        or config["unknown_request_cap_nusd"] != RESERVE_PER_REQUEST
        or SLOTS[STOP] != "P22-A"
    ):
        raise ValueError("Unexpected retry bounds")
    contents = {k: (ARCHIVE / k).read_bytes() for k in config["hashes"]}
    if any(sha(data) != config["hashes"][k] for k, data in contents.items()):
        raise ValueError("Changed interruption record")
    rows = recount.load()
    recount.describe(rows)
    rows += [json.loads(line) for line in contents["sessions.jsonl"].splitlines()]
    details = [json.loads(line) for line in contents["diagnostics.jsonl"].splitlines()]
    failure = json.loads(contents["P22-A.json"])
    first, lost, halt = failure["observed_events"]
    if (
        len(rows) != STOP
        or [d["slot"] for d in details] != list(SLOTS[amendment.PREFIX : STOP])
        or failure["slot"] != SLOTS[STOP]
        or failure["held"] != SESSION_RESERVE
        or failure["accounted"]
        or failure["open"]
        or failure["strict"]
        or failure["tools"]
        or failure["answer_hash"] != sha("")
        or failure["source"] != sha(tasks()[STOP // 2].case.source())
        or first["type"] != "request"
        or first["n"] != 1
        or first["kind"] != "main"
        or lost != dict(type="unsettled", n=1, status=0)
        or halt != dict(type="halt", reason="transport")
        or report.summarize([*rows, failure]) != json.loads(contents["summary.json"])
    ):
        raise ValueError("Only the single interrupted first request is eligible")
    return rows, details, failure


def schedule():
    pairs = tasks()[STOP // 2 :]
    if tuple(q.id + "-" + a for q in pairs for a in q.order) != SLOTS[STOP:]:
        raise ValueError("Invalid retry order")
    return pairs


class Recovery(amendment.Continuation):
    """The frozen report indexes 72 task slots. Budget and on-disk attempts include #43."""

    prior_attempts = 1
    unknown_bound = RESERVE_PER_REQUEST

    def __init__(self, directory):
        self.prefix, _, _ = interrupted()
        if self.prefix[: amendment.PREFIX] != amendment.original(directory):
            raise ValueError("Unmatched prefix")
        Journal.__init__(self, directory.parent / FOLDER)
        self.started = len(self.prefix)
        self.used = sum(r["held"] for r in self.prefix) + self.unknown_bound
        store(
            self.folder / "run.json",
            dict(
                recovery=RECOVERY,
                carried_attempts=self.attempted,
                settled=self.started,
                estimated_nusd=sum(r["estimate_nusd"] for r in self.prefix),
                unknown_bound_nusd=self.unknown_bound,
                combined_peak_bound_nusd=self.used,
                max_sessions=PAID_CAP,
                limit_nusd=LIMIT,
            ),
        )

    def reserve(self, slot):
        if self.attempted >= PAID_CAP or self.started < STOP:
            raise PermissionError("No further paid attempts")
        lease = super().reserve(slot)
        entry = json.loads(lease.read_bytes())
        # Re-label the physical attempt before any launch. Existing P22-A lives elsewhere.
        store(lease, dict(entry, attempt=self.attempted, position=self.started))
        return lease
