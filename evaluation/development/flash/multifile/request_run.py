"""Final user-approved per-request quota. Can only start once from the closed 65th slot."""

import argparse
import json
import os
import socket
import ssl
import tempfile
import time
from pathlib import Path

from cairn.git import git

from ..pilot.billing import measured, store
from ..pilot.host import seed
from ..pilot.tasks import SESSION_SECONDS, encode, sha
from .accounting import unanswered
from .analysis import require
from .host import versions
from .ledger import LIMIT, SCHEDULE
from .request_account import CAP, RETRIES, STARTS, meter, reserved, verify_prefix
from .request_host import session
from .resume import Remainder
from .run import authorize, private
from .tasks import HERE, tasks


class Metered(Remainder):
    def __init__(self, path):
        state = verify_prefix(path)
        self.folder = path
        self.started = state["starts"]
        self.done = state["completed"]
        self.used = state["upper_nusd"]
        self.extras = len(state["retried"])
        self.retry_due = state["retry_due"]
        self.pending = None
        self.stop = False
        self.retried = True  # Disable the previous ledger's automatic retry branch.

    def reserve(self, slot, *, retry=False):
        require(
            not self.pending
            and not self.stop
            and self.done < len(SCHEDULE)
            and self.started < STARTS
            and self.started == self.done + self.extras + int(self.retry_due)
            and self.used + CAP <= LIMIT
            and slot == SCHEDULE[self.done]
            and retry == self.retry_due
            and (not retry or self.extras < RETRIES)
        )
        name = slot + ("-retry" if retry else "")
        path = self.folder / (name + ".json")
        require(not path.exists() and not (self.folder / "meter" / (name + ".jsonl")).exists())
        self.started += 1
        self.extras += int(retry)
        self.lease = dict(
            slot=name,
            planned=slot,
            attempt=self.started,
            open=True,
            previous_nusd=self.used,
            held=CAP,
            deadline=time.time_ns() // 1_000_000 + SESSION_SECONDS * 1000,
        )
        self.used += CAP
        self.pending = path
        store(path, self.lease)
        return path

    def _close(self, amount, **fields):
        # The older whole-session ledger always releases eight request caps.
        # Here only the current request was reserved. Start from the last
        # reconciled cumulative total and add all observed charges exactly once.
        previous = self.lease["previous_nusd"]
        require(self.used == previous + CAP and 0 < amount <= LIMIT - previous)
        row = dict(self.lease, **fields, open=False, held=amount, meter=self.wire)
        store(self.pending, row)
        self.used = previous + amount
        self.pending = None
        return row

    def settle(self, slot, events, elapsed, assessment=None):
        require(
            not self.stop
            and self.pending
            and self.lease["planned"] == slot
            and json.loads(self.pending.read_bytes()) == self.lease
        )
        # Check every reservation *and* its following charge, including the
        # order, independently of the Node process. Incomplete streams stop.
        self.wire = meter(self.folder / "meter" / (self.pending.stem + ".jsonl"))
        self.stop = True
        previous = self.lease["previous_nusd"]
        if assessment is None:
            require(
                not self.retry_due
                and self.extras < RETRIES
                and unanswered(events)
                and self.wire == reserved(previous, None)
            )
            self.retry_due = True
            result = self._close(
                CAP,
                accounted=False,
                reason="first_unanswered",
                elapsed_ms=elapsed,
                events=events,
            )
            self.stop = False
            return result
        calls = measured(events)
        require(bool(calls) and self.wire == reserved(previous, calls))
        self.stop = False
        return super().settle(slot, events, elapsed, assessment)


def check_tls():
    """No credential or HTTP data. A failed connection check does not start a host."""
    context = ssl.create_default_context()
    host = "api.deepseek.com"
    for i in range(3):
        started = time.monotonic()
        try:
            with socket.create_connection((host, 443), timeout=5) as raw:
                with context.wrap_socket(raw, server_hostname=host) as conn:
                    require(conn.version() in ("TLSv1.2", "TLSv1.3"))
                    return dict(attempts=i + 1, ms=round(1000 * (time.monotonic() - started)))
        except ssl.SSLCertVerificationError:
            raise
        except OSError:
            if i == 2:
                raise
            time.sleep(2 ** (i + 1))


def files():
    return {
        f: sha((HERE / f).read_bytes())
        for f in (
            "REQUESTS.md",
            "protocol.json",
            "metered.mjs",
            "request_account.py",
            "request_host.py",
            "request_run.py",
        )
    }


def dispatch(directory):
    dsh, credentials = authorize(directory)
    lock = directory / "requests.sha256"
    require(
        private(lock)
        and lock.read_text().strip() == sha(encode(files()))
        and "CAIRN_REQUEST_SPEC" not in os.environ
        and STARTS == 119
        and RETRIES == 11
        and LIMIT == 10_000_000_000
        and CAP == 786_432_000
    )
    path = directory / "paid"
    journal = Metered(path)
    base = path / "meter"
    base.mkdir(mode=0o700, exist_ok=False)
    store(base / "sources.json", files())
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="approved-builds-") as temp:
        builds = versions(Path(temp))
        for task in tasks()[20:]:
            with tempfile.TemporaryDirectory(dir="/tmp", prefix="flows-") as tmp:
                root = Path(tmp)
                pin = seed(root, task)
                head = git(root / "original", "rev-parse", "HEAD").strip().decode()
                for arm in task.order:
                    while True:
                        require(journal.used + CAP <= LIMIT and journal.started < STARTS)
                        store(base / f"tls-{journal.started + 1}.json", check_tls())
                        row = session(task, arm, root, pin, builds, dsh, credentials, journal)
                        if not journal.retry_due:
                            break
                    require(row["head"] == head and row["memory"] == sha(pin))
    require(
        journal.done == 108
        and journal.started == journal.done + journal.extras <= STARTS
        and journal.used <= LIMIT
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
