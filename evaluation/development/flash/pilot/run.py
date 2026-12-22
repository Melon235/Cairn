"""Explicit paid entrypoint. No pytest, make, replay or documentation example can opt in."""

import argparse
import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from ..audit import verify
from .amendment import Continuation, remaining_tasks
from .billing import LIMIT, SESSION_RESERVE, store
from .host import launch, prepare, seed
from .recovery import Recovery, schedule
from .report import summarize
from .score import facts, return_value, score
from .tasks import HERE, MANIFEST, check_manifest, sha, tasks

PROJECT = HERE.parents[3]
CANDIDATE = HERE.parent / "evidence/candidate.json"
SCHEDULE = "2ed3c6ba710d4684dc16d297a5dd8d3de36cc74bfd3740d827e657590ca8a9d5"
PROTOCOL = "5975d564731f9741a5e5dabc4152e4b1fbf5fa1035d665eceb70aaa734fd5958"
# Restarting the 72-slot schedule remains forbidden under the amendment.
CLOSED_SCHEDULES = frozenset({SCHEDULE})
EXTENSION_CLOSED = True
RECOVERY_CLOSED = True


def frozen_metadata():
    """Check the published evidence without requiring a future checkout to equal this release."""
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    check_manifest()
    verify()
    if (
        sha(MANIFEST.read_bytes()) != SCHEDULE
        or sha((HERE / "protocol.json").read_bytes()) != PROTOCOL
        or sha(CANDIDATE.read_bytes())
        != "0124ca38d3ec07a86463175eb45bf6eb976b62658b54a586b1915c8ddbae154c"
    ):
        raise ValueError("Review a new candidate before running")
    candidate = json.loads(CANDIDATE.read_bytes())
    rehearsals = json.loads((CANDIDATE.parent / "loopback.json").read_bytes())
    for row, (task, arm) in zip(
        rehearsals, [(q, a) for q in tasks() for a in q.order], strict=True
    ):
        if not (
            row["script"] == task.id
            and row["arm"] == arm
            and row["entry"]
            and row["reference"] == task.case.expected
            and row["citation"] == task.cites
            and row["sent"] == 2 + bool(task.case.samples) + bool(task.case.fix)
            and 0 < row["first_bytes"] <= 4096
        ):
            raise ValueError("Rehearsal mismatch")
    return candidate


def preflight():
    """Require both the qualified production code and the reviewed trial implementation."""
    candidate = frozen_metadata()
    protocol = json.loads((HERE / "protocol.json").read_bytes())
    for base, record in [(PROJECT, candidate), (HERE, protocol)]:
        for name, digest in record["sha256"].items():
            path = base / name
            if path.is_symlink() or not path.is_file() or sha(path.read_bytes()) != digest:
                raise ValueError("Implementation drift")
    qualification = CANDIDATE.parent / "qualification.json"
    if not qualification.is_file() or qualification.is_symlink():
        raise ValueError("Missing offline verification record")
    record = json.loads(qualification.read_bytes())
    expected = {
        path.name: sha(path.read_bytes())
        for path in CANDIDATE.parent.iterdir()
        if path.is_file() and path != qualification
    }
    if (
        record["runtime"] != candidate["commit"]
        or record["result_files"] != expected
        or record["offline"]["paired_script"] != 36
        or not record["supplement"]["restored"]
        or any(
            record[k]["failed"] != 0 or record[k]["skipped"] != 0
            for k in ("offline", "final_fast_checks", "compatibility")
        )
    ):
        raise ValueError("Unverified evidence for the current release")
    return candidate["commit"]


def live(folder, clearance):
    preflight()
    if SCHEDULE in CLOSED_SCHEDULES:
        raise PermissionError("Closed pilot. Use the offline pilot.recount command.")
    raise PermissionError("No approved fresh schedule")


def diagnostics(slot, result):
    """After grading only. No free text, arguments, generated code or receipt IDs."""
    items = [event for event in result["events"] if event["type"] == "result"]
    allowed = {"read", "edit", "cairn_read", "cairn_verify", "run_checks"}
    outcome = next(
        (
            r.get("disposition")
            for r in reversed(result["evidence"])
            if r["event"] == "delivery"
        ),
        None,
    )
    delivery = {"CHECKED", "BLOCKED", "INCOMPLETE", "NO_REQUIREMENTS", "UNCONFIRMED"}
    item = return_value(result["answer"])
    cite = item.get("cite", "")
    family = "empty" if item else "unparsed"
    if cite:
        family = "R" if cite.startswith("[R:") else "C" if cite.startswith("[C:") else "other"
        if cite.startswith("app/") and "#L" in cite:
            family = "path"
    return dict(
        slot=slot,
        disposition=outcome if outcome in delivery else None,
        cite_form=family,
        recalled=result["recalled"],
        exit_ok=result["code"] == 0,
        request_limit=any(
            e["type"] == "halt" and e["reason"] == "request_limit" for e in result["events"]
        ),
        tool_results=[
            [r["name"] if r["name"] in allowed else "other", r["ok"] is True] for r in items
        ],
    )


def continue_trial(directory):
    """Use the one authorized suffix once. The old entry point never starts an empty ledger."""
    if EXTENSION_CLOSED:
        raise PermissionError("Closed extension. Use the offline comparison.")
    return _dispatch(directory, remaining_tasks(), Continuation)


def retry_once(directory):
    if RECOVERY_CLOSED:
        raise PermissionError("Retry already consumed. Use the offline comparison.")
    return _dispatch(directory, schedule(), Recovery)


def _dispatch(directory, jobs, ledger_type):
    if ledger_type not in (Continuation, Recovery) or (
        EXTENSION_CLOSED if ledger_type is Continuation else RECOVERY_CLOSED
    ):
        raise PermissionError("Closed dispatch. Use the offline comparison.")
    preflight()
    if not directory.is_absolute() or directory.resolve().is_relative_to(PROJECT):
        raise ValueError("Use the original journal outside the checkout")
    dsh = Path(os.environ["CAIRN_DSH_TEST_BIN"])
    dsn = urlsplit(os.environ["CAIRN_DSN"])
    if (
        dsn.scheme not in {"postgresql", "postgres"}
        or dsn.hostname not in {"127.0.0.1", "::1"}
        or dsn.query
        or dsn.fragment
        or dsn.path != "/cairn_flash"
    ):
        raise ValueError("Use an isolated disposable loopback database named cairn_flash")
    credentials = Path(os.getenv("DSH_HOME", Path.home() / ".dsh")) / ".credentials.yaml"
    if (
        not credentials.is_absolute()
        or credentials.is_symlink()
        or not credentials.is_file()
        or credentials.stat().st_uid != os.getuid()
        or credentials.stat().st_mode & 0o077
    ):
        raise PermissionError("Use a private dsh-managed binding")
    journal = ledger_type(directory)
    for q in jobs:
        identity = None
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="synthetic-") as temp:
            root = Path(temp)
            pin = seed(root, q)
            for arm in q.order:
                if journal.used + SESSION_RESERVE > LIMIT:
                    print("Session reserve exceeds remaining budget", flush=True)
                    return summarize(journal.records())
                slot = q.id + "-" + arm
                prepared = prepare(root, q, arm, pin, dsh, credentials=credentials)
                lease = journal.reserve(slot)
                result = launch(*prepared, dsh, q, lease=lease)
                reference = facts(root, q.case, result["source"])
                blind = score(q, result, reference)
                # Retain the assignment only after grading. No credentials, prompts, absolute
                # paths, raw model responses, sources, tool arguments or database bindings.
                row = dict(slot=slot, head=result["head"], memory=result["memory"], **blind)
                journal.settle(row, result["events"])
                store(journal.folder / f"{slot}.diagnostic.json", diagnostics(slot, result))
                print(
                    slot,
                    "sessions",
                    journal.attempted,
                    "reserved_or_peak_nusd",
                    journal.used,
                    flush=True,
                )
                if journal.stopped:
                    return summarize(journal.records())
                current = (row["head"], row["memory"])
                if not all(current) or (identity is not None and current != identity):
                    raise ValueError("Pair inputs diverged")
                if not q.case.fix and row["source"] != sha(q.case.source()):
                    raise ValueError("Investigation changed the source")
                identity = current
    return summarize(journal.records())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--retry-p22-assist-once",
        action="store_true",
        required=True,
        help="Consumed. Use evaluation.development.flash.pilot.comparison offline.",
    )
    parser.add_argument("--original-journal", required=True, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    print(json.dumps(retry_once(args.original_journal), indent=2))


if __name__ == "__main__":
    main()
