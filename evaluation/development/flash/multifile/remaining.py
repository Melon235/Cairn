"""Single-use remainder at M19-A. Four authorized retries total, one per distinct slot."""

import argparse
import json
import os
import tempfile
import time
from pathlib import Path

from cairn.git import git

from ..pilot.billing import store
from ..pilot.host import seed
from ..pilot.tasks import SESSION_SECONDS, encode, sha
from .accounting import RETRIES, REVIEW, STARTS, stopped, unanswered
from .analysis import require
from .host import versions
from .ledger import LIMIT, RESERVE_PER_REQUEST, SCHEDULE, SESSION_RESERVE
from .resume import Remainder, amendment
from .run import authorize, private, session
from .tasks import HERE, tasks


class Completion(Remainder):
    def __init__(self, path):
        previous = stopped(path)
        self.folder = path
        self.started = previous["starts"]
        self.done = previous["completed"]
        self.used = previous["upper_nusd"]
        self.retry_due = previous["retry_due"]
        self.extras = len(previous["retried"])
        self.pending = None
        self.stop = False
        # Leave the sealed original single retry disabled. Only the new,
        # per-slot eligibility check below can authorize any further retry.
        self.retried = True

    def reserve(self, slot, *, retry=False):
        if (
            self.pending
            or self.stop
            or self.done >= len(SCHEDULE)
            or self.started >= STARTS
            or self.started != self.done + self.extras + int(self.retry_due)
            or self.used + SESSION_RESERVE > LIMIT
            or slot != SCHEDULE[self.done]
            or retry != self.retry_due
            or (retry and self.extras >= RETRIES)
        ):
            raise PermissionError("Not an approved next position")
        name = slot + ("-retry" if retry else "")
        path = self.folder / (name + ".json")
        if path.exists():
            raise PermissionError("Already started")
        self.started += 1
        self.extras += int(retry)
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

    def settle(self, slot, events, elapsed, assessment=None):
        if (
            assessment is None
            and not self.retry_due
            and self.extras < RETRIES
            and unanswered(events)
        ):
            require(
                not self.stop
                and self.pending
                and self.lease["planned"] == self.lease["slot"] == slot
                and json.loads(self.pending.read_bytes()) == self.lease
            )
            self.retry_due = True
            return self._close(
                RESERVE_PER_REQUEST,
                accounted=False,
                reason="first_unanswered",
                elapsed_ms=elapsed,
                events=events,
            )
        return super().settle(slot, events, elapsed, assessment)


def approval():
    return {
        name: sha((HERE / name).read_bytes())
        for name in ("RETRY.md", "protocol.json", "accounting.py", "remaining.py")
    }


def dispatch(directory):
    dsh, credentials = authorize(directory)
    lock = directory / "completion.sha256"
    path = directory / "paid"
    require(
        private(lock)
        and lock.read_text().strip() == sha(encode(approval()))
        and sha(encode(amendment())) == REVIEW
        and json.loads((path / "continuation/sources.json").read_bytes()) == amendment()
        and STARTS == 112
        and RETRIES == 4
        and LIMIT == 10_000_000_000
    )
    journal = Completion(path)
    (path / "completion").mkdir(mode=0o700, exist_ok=False)
    store(path / "completion" / "sources.json", approval())
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="approved-builds-") as temp:
        builds = versions(Path(temp))
        for task in tasks()[18:]:
            with tempfile.TemporaryDirectory(dir="/tmp", prefix="flows-") as tmp:
                root = Path(tmp)
                pin = seed(root, task)
                head = git(root / "original", "rev-parse", "HEAD").strip().decode()
                for arm in task.order:
                    row = session(task, arm, root, pin, builds, dsh, credentials, journal)
                    if journal.retry_due:
                        row = session(task, arm, root, pin, builds, dsh, credentials, journal)
                    require(row["head"] == head and row["memory"] == sha(pin))
    require(
        journal.done == 108
        and journal.started == journal.done + journal.extras <= STARTS
        and not journal.pending
        and not journal.retry_due
        and not journal.stop
    )
    print("COMPLETE", journal.started, journal.used, flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--authorized-directory", required=True, type=Path)
    dispatch(parser.parse_args().authorized_directory)
