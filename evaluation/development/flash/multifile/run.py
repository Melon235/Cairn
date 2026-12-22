"""One explicitly authorized paid run, never reached by tests, build, recount or import."""

import argparse
import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from ..pilot.billing import store
from ..pilot.host import seed
from ..pilot.tasks import sha
from ..versions import ROOT
from .host import launch, prepare, versions
from .ledger import Ledger, first_unanswered
from .oracle import facts
from .protocol import preflight
from .score import grade
from .tasks import HERE, tasks

# The private one-run authorization is not a provider key. It is bound to one
# outside-worktree directory and has no use on another checkout or in a package.
PERMIT = "f76389c6a2cb1a0b32d161d0f01d263a8283976d7e424ac7a143f6d71dd6be4d"


def private(path):
    return (
        path.is_absolute()
        and not path.is_symlink()
        and path.is_file()
        and path.stat().st_uid == os.getuid()
        and not path.stat().st_mode & 0o077
    )


def authorize(directory):
    if (HERE / "results").exists():
        raise PermissionError("This trial has closed")
    if (
        not directory.is_absolute()
        or directory.resolve() != directory
        or directory.is_relative_to(ROOT)
    ):
        raise ValueError("A private external journal is required")
    token = directory / "authorized.sha"
    lock = directory / "protocol.sha256"
    if (
        directory.stat().st_mode & 0o077
        or not private(token)
        or not private(lock)
        or sha(token.read_bytes() + str(directory).encode()) != PERMIT
        or lock.read_text().strip() != sha((HERE / "protocol.json").read_bytes())
    ):
        raise PermissionError("No matching approval and preflight record")
    dsn = urlsplit(os.environ["CAIRN_DSN"])
    if (
        dsn.scheme != "postgresql"
        or dsn.hostname != "127.0.0.1"
        or dsn.path != "/cairn_flash"
        or not dsn.port
        or dsn.query
        or dsn.fragment
    ):
        raise ValueError("Use a temporary local database")
    if any(
        k in os.environ
        for k in (
            "DEEPSEEK_API_KEY",
            "NODE_OPTIONS",
            "CAIRN_SYNTHETIC_SPEC",
            "DSH_HOME",
            "DEEPSEEK_BASE_URL",
        )
    ):
        raise PermissionError("Unexpected host override")
    credentials = Path.home() / ".dsh/.credentials.yaml"
    if not private(credentials):
        raise PermissionError("Only a private dsh credential binding is supported")
    dsh = Path(os.environ["CAIRN_DSH_TEST_BIN"])
    preflight(dsh)
    return dsh, credentials


def session(task, arm, root, pin, builds, dsh, credentials, journal):
    slot = task.id + "-" + arm
    prepared = prepare(
        root, task, arm, pin, dsh, builds, credentials=credentials, retry=journal.retry_due
    )
    lease = journal.reserve(slot, retry=journal.retry_due)
    print("START", lease.stem, journal.started, journal.used, flush=True)
    run = launch(*prepared, dsh, task, lease=lease)
    events = run["events"]
    assessment = None
    if not first_unanswered(events) and not any(e["type"] == "unsettled" for e in events):
        reference = facts(root, task.case, run["changes"])
        assessment = grade(task, run, reference)
        # Local replay material is outside the repo. Only admitted synthetic
        # changes, event digests and probe observations, no transcript or SDK data.
        store(
            journal.folder / "proof" / lease.name,
            dict(
                changes=run["changes"],
                events=[r for r in events if r["type"] != "draft"],
                evidence=[r for r in run["evidence"] if r["event"] == "observation"],
                code=run["code"],
                timeout=run["timeout"],
                overflow=run["overflow"],
                recalled=run["recalled"],
            ),
        )
    result = journal.settle(slot, events, run["elapsed"], assessment)
    print(
        "CLOSED",
        lease.stem,
        journal.done,
        journal.used,
        result["held"],
        run["elapsed"],
        len(result.get("calls", [])),
        result.get("reason", "ok"),
        flush=True,
    )
    if journal.stop:
        raise RuntimeError("Operational stop. Keep the original journal")
    return assessment


def dispatch(directory):
    dsh, credentials = authorize(directory)
    journal = Ledger(directory / "paid")
    (journal.folder / "proof").mkdir(mode=0o700)
    store(journal.folder / "protocol.json", json.loads((HERE / "protocol.json").read_bytes()))
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="approved-builds-") as temp:
        builds = versions(Path(temp))
        for task in tasks():
            identities = set()
            with tempfile.TemporaryDirectory(dir="/tmp", prefix="flows-") as tmp:
                root = Path(tmp)
                pin = seed(root, task)
                for arm in task.order:
                    row = session(task, arm, root, pin, builds, dsh, credentials, journal)
                    if journal.retry_due:
                        row = session(task, arm, root, pin, builds, dsh, credentials, journal)
                    identities.add((row["head"], row["memory"]))
                    if len(identities) != 1 or not row["head"] or row["memory"] != sha(pin):
                        raise RuntimeError("Mismatched subject. Stop with the original journal")
    if journal.done != 108 or journal.pending or journal.retry_due or journal.stop:
        raise RuntimeError("Incomplete trial")
    print("COMPLETE", journal.started, journal.used, flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--authorized-directory", required=True, type=Path)
    dispatch(parser.parse_args().authorized_directory)
