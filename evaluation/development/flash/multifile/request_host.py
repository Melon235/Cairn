"""Metered transport for the final 16 tasks. Equivalent host and scorer checked in tests."""

import os
import signal
import subprocess
import time

from cairn.git import git

from ..pilot.billing import store
from ..pilot.host import read_events, write
from ..pilot.tasks import SESSION_SECONDS, sha
from .checker import fileset
from .host import prepare
from .ledger import first_unanswered
from .oracle import facts
from .score import grade
from .tasks import HERE


def launch(owner, folder, env, spec, dsh, task, *, port=None, lease=None):
    """Only one instance per profile; a live launch requires a separate durable reservation."""
    if lease is None:
        raise RuntimeError("Reservation required even for offline rehearsal")
    spec.update(
        slot=lease.stem,
        lease=str(lease),
        meter=str(lease.parent / "meter" / (lease.stem + ".jsonl")),
    )
    if port is not None and spec["synthetic"]:
        spec.update(transport="script", port=port)
    elif (
        lease is not None
        and port is None
        and not spec["synthetic"]
        and "DEEPSEEK_API_KEY" not in env
    ):
        spec.update(transport="official", slot=lease.stem, lease=str(lease))
    else:
        raise RuntimeError("No admissible transport")
    env.update(CAIRN_REQUEST_SPEC=str(write(folder / "launch.json", spec)))
    cmd = [
        "node",
        "--import=" + (HERE / "metered.mjs").as_uri(),
        dsh,
        "--profile",
        "cairn",
        "--permission-mode",
        "workspace-write",
        "--approval-policy",
        "never",
        "-",
    ]
    cwd = owner.bound.repo
    pin = owner.store.head()
    start = time.monotonic()
    timed_out = False
    child = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        start_new_session=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        out, err = child.communicate(task.prompt().encode(), timeout=SESSION_SECONDS)
    except BaseException as exc:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGKILL)
        out, err = child.communicate(timeout=5)
        if not isinstance(exc, subprocess.TimeoutExpired):
            raise
        timed_out = True
    elapsed = round((time.monotonic() - start) * 1000)
    events = read_events(folder / "events.jsonl")
    traces = [r for p in (folder / "trace").glob("cairn-*.jsonl") for r in read_events(p)]
    evidence = [r for p in (folder / "proof").glob("review-*.jsonl") for r in read_events(p)]
    if port is not None and (child.returncode or not out.strip()):
        print("Offline only", err[-1350:].decode(errors="replace"), events[-1:] or "no events")
    if owner.store.head() != pin:
        raise RuntimeError("Unexpected change to memory")
    files = {
        str(f.relative_to(cwd)): f.read_bytes()
        for f in cwd.rglob("*")
        if ".git" not in f.relative_to(cwd).parts and f.is_file()
    }
    original = {k: v.encode() for k, v in task.files().items()}
    original[".cairn/project.yaml"] = (
        folder.parent / "original/.cairn/project.yaml"
    ).read_bytes()
    allowed = set(spec["editable"])
    if (
        files.keys() != original.keys()
        or any(files[k] != v for k, v in original.items() if k not in allowed)
        or any(f.is_symlink() for f in cwd.rglob("*"))
        or git(cwd, "rev-parse", "HEAD") != git(folder.parent / "original", "rev-parse", "HEAD")
    ):
        raise RuntimeError("Unexpected change outside approved scope")
    changes = {p: files[p].decode() for p in sorted(allowed) if files[p] != original[p]}
    fileset(task.case.files(), changes, allowed)
    calls = [r for p in (folder / "trace").glob("assessment-*.jsonl") for r in read_events(p)]
    drafts = [r["value"] for r in events if r["type"] == "draft"]
    if any(r["type"] == "request" and r["kind"] != "main" for r in events):
        raise RuntimeError("Unscheduled compaction")
    if len(drafts) > 1:
        raise RuntimeError("Multiple terminal answers")
    recall = next((r for r in traces if r["event"] == "recall"), {})
    if recall and (recall.get("revision") != pin or recall.get("ranking") != "LOCAL_BM25"):
        raise RuntimeError("Unapproved memory view")
    cwd.rename(folder / "result")
    return dict(
        answer=out.decode(errors="replace").strip(),
        code=child.returncode,
        timeout=timed_out,
        elapsed=elapsed,
        events=events,
        evidence=evidence,
        changes=changes,
        draft=drafts[-1] if drafts else "",
        calls=calls,
        recalled=bool(recall),
        overflow=b"MANDATORY_CONTEXT_OVERFLOW" in err,
        memory=sha(pin),
        head=recall.get("head"),
    )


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
