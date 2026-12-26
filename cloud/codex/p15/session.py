"""Cloud copy of the frozen launcher. Only add IPC and discard private stderr."""

import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path

from cairn.git import git
from evaluation.development.flash.construction.trial.host import (
    HERE,
    SECONDS,
    collect,
    read_events,
    sha,
    write,
)

from .identity import exclusive


def bind_reference(folder, env, spec):
    """Give dsh the digest of a scoped IPC grant. Never accept a provider credential."""
    config = folder / "runtime/profiles/cairn/cordis.patch.yml"
    rows = json.loads(config.read_bytes())
    (service,) = [r for r in rows if r.get("id") == "credentials"]
    reference = folder / "relay.yaml"
    if (
        env["DSH_HOME"] != str(folder / "runtime")
        or service["config"] != {"path": str(reference), "watch": False}
        or not re.fullmatch("[0-9a-f]{64}", spec["grant"])
    ):
        raise PermissionError("Expected an isolated managed grant")
    exclusive(reference, f"version: 1\nrefs:\n  DEEPSEEK_API_KEY: {spec['grant']}\n".encode())


def launch(prepared, folder, dsh, prior, lease, *, port=None, frozen=None):
    repo, visible, owner, index, setup_ms, env, spec = prepared
    permit = json.loads(lease.read_bytes())
    mode = "official" if port is None else "loopback"
    if (
        not permit["open"]
        or permit["transport"] != mode
        or {
            "DEEPSEEK_API_KEY",
            "DEEPSEEK_BASE_URL",
            "OPENAI_API_KEY",
            "NODE_OPTIONS",
            "NODE_PATH",
            "YARD_SPEC",
            "HTTPS_PROXY",
            "HTTP_PROXY",
        }
        & env.keys()
        or (port is None and (not frozen or spec["synthetic"]))
        or (port is not None and (frozen or not spec["synthetic"]))
    ):
        raise PermissionError("Transport not authorized")
    if port is None:
        bind_reference(folder, env, spec)
    spec.update(
        slot=permit["slot"],
        contract=permit["contract"],
        lease=str(lease),
        transport=mode,
        port=port,
        frozen=frozen,
    )
    env.update(YARD_SPEC=str(write(folder / "launch.json", spec)))
    cmd = [
        "node",
        "--import=" + Path(__file__).with_name("bridge.mjs").as_uri(),
        "--import=" + (HERE / "meter.mjs").as_uri(),
        dsh,
        "--profile",
        "cairn",
        "--permission-mode",
        "workspace-write",
        "--approval-policy",
        "never",
        "-",
    ]
    start = time.monotonic()
    timed_out = False
    process = subprocess.Popen(
        cmd,
        cwd=repo,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        out, err = process.communicate(spec["prompt"].encode(), timeout=SECONDS)
    except BaseException as exc:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
        out, err = process.communicate(timeout=5)
        if not isinstance(exc, subprocess.TimeoutExpired):
            raise
        timed_out = True
    elapsed = round((time.monotonic() - start) * 1000)
    events = read_events(folder / "events.jsonl")
    meter = read_events(folder / "meter.jsonl")
    traces = [r for p in (folder / "trace").glob("cairn-*.jsonl") for r in read_events(p)]
    assessed = [
        r for p in (folder / "trace").glob("assessment-*.jsonl") for r in read_events(p)
    ]
    reviews = [r for p in (folder / "proof").glob("review-*.jsonl") for r in read_events(p)]
    recall = next((r for r in traces if r["event"] == "recall"), {})
    if owner is not None:
        if owner.store.head() != index["pin"] or (
            recall
            and (
                recall.get("revision") != index["pin"] or recall.get("ranking") != "LOCAL_BM25"
            )
        ):
            raise RuntimeError("Unexpected memory")
    if (spec["arm"] == "N" and traces) or (spec["arm"] != "B" and (assessed or reviews)):
        raise RuntimeError("Intervention mismatch")
    seed = repo.parent / "original"
    if git(repo, "rev-parse", "HEAD") != git(seed, "rev-parse", "HEAD") or (
        owner is not None
        and (repo / ".cairn/project.yaml").read_bytes()
        != (seed / ".cairn/project.yaml").read_bytes()
    ):
        raise RuntimeError("Changed history or project")
    after = collect(repo, visible, prior, spec["stage"])
    repo.rename(folder / "result")
    return after, dict(
        code=process.returncode,
        timeout=timed_out,
        output=bool(out.strip()),
        answer_sha256=sha(out),
        elapsed_ms=elapsed,
        setup_ms=setup_ms,
        events=events,
        meter=meter,
        index=index,
        recall=bool(recall),
        exposure={
            "items": len(recall.get("items", [])),
            "partial": recall.get("partial", False),
            "degraded": recall.get("degraded", False),
            "cited": sum(len(r.get("cited", [])) for r in traces if r["event"] == "assistant"),
            "bridge_ms": sum(r["elapsed_ms"] for r in assessed if r["event"] == "bridge"),
            "verdicts": [r.get("disposition") for r in reviews if r["event"] == "delivery"],
        },
        assessments=len(assessed),
        reviews=len(reviews),
    )
