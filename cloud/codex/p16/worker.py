"""Disconnected dsh (native-arm fixture) and grade workers. No production entry point."""

import os
import socket
import tempfile
from pathlib import Path

from cloud.codex.p15 import gate, identity, session
from cloud.codex.p15b import isolate
from cloud.codex.p15b.common import receive, save, send
from evaluation.development.flash.construction.trial import host, runner
from evaluation.development.flash.construction.trial.base import (
    changed,
    digest,
    scope,
    tree_hash,
)
from evaluation.development.flash.construction.trial.judge import judge
from evaluation.development.flash.construction.trial.ledger import require

from .events import WorkerFailure, reason


def _call(packet, trace, request, ipc=None):
    # Keep the frozen mount, env, network and capability policy. Change only the module.
    cmd = [*isolate.sandbox("worker", ipc)[:-1], "cloud.codex.p16.worker"]
    with isolate.child(cmd) as proc:
        send(packet, proc.stdin)
        with trace.at("receive", request):
            response = receive(proc.stdout)
        if "failure" in response:
            raise WorkerFailure(response["failure"])
        return response["result"]


def _text(tree):
    return {k: v.decode() for k, v in tree.items()}


def _bytes(tree):
    return {k: v.encode() for k, v in tree.items()}


def grade(slot, before, patch, raw, trace):
    packet = dict(
        action="grade",
        slot=slot,
        before=_text(before),
        patch=patch,
        finished=runner.finished(raw),
    )
    return _call(packet, trace, sum(e["type"] == "request" for e in raw["events"]))


def native(relay, chain):
    """Use the original dsh, meter, loopback service and collection policy."""
    require(type(relay.transport) is gate.Loopback and relay.arm == "N", "Native fixture only")
    packet = dict(
        action="session",
        slot=relay.slot,
        snapshots=[_text(t) for t in chain],
        lease=relay.lease,
        grant=digest(relay.grant),
        port=relay.transport.port,
    )
    with tempfile.TemporaryDirectory() as tmp:
        with gate.channel(relay, Path(tmp) / "messages"):
            result = _call(packet, relay.trace, None, Path(tmp))
    return chain[-1] | _bytes(result["patch"]), result["raw"]


def evaluate(job, *, seed=None, folder=None):
    slot = job["slot"]
    if job["action"] == "grade":
        before = _bytes(job["before"])
        after = before | _bytes(job["patch"])
        require(scope(before, after, slot["stage"]), "Changed a protected path")
        return judge(before, after, slot["feature"], slot["stage"], job["finished"])
    require(
        job["action"] == "session"
        and (slot["arm"] == "N" or (seed is not None and "CAIRN_DSN" in os.environ))
        and job["lease"]["transport"] == "loopback",
        "Loopback fixture only",
    )
    chain = [_bytes(t) for t in job["snapshots"]]
    prior = chain[-1]
    dsh = Path(os.environ["CAIRN_DSH_TEST_BIN"])
    folder = folder or Path("/run/session")
    project = seed.name if seed is not None else "yardnative"
    seed = seed or Path("/run/seed")
    reused = (seed / "index.json").exists()
    state = host.prepare(seed, folder, slot, chain, project, dsh, folder / "synthetic.yaml")
    save(folder / "lease", job["lease"])
    state[-1].update(channel="/ipc/messages", grant=job["grant"])
    after, raw = session.launch(state, folder, dsh, prior, folder / "lease", port=job["port"])
    raw.update(prior=tree_hash(prior), seed_reused=reused)
    return dict(raw=raw, patch={k: after[k].decode() for k in changed(prior, after)})


if __name__ == "__main__":
    os.umask(0o077)
    try:
        require(
            not identity.ROOT.exists()
            and not Path("/run/docker.sock").exists()
            and {name for _, name in socket.if_nameindex()} == {"lo"}
            and not {"DEEPSEEK_API_KEY", "OPENAI_API_KEY", "CAIRN_DSN"} & os.environ.keys(),
            "Isolation",
        )
        result = evaluate(receive())
    except Exception as exc:
        send(dict(failure=reason(exc)))
    else:
        send(dict(result=result))
