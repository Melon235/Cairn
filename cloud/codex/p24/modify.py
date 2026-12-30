"""Offline work-order controller. No participant sees the answer or the judge."""

import sys
import tempfile
from pathlib import Path

from cairn.binding import marker
from cairn_continuity.use import Trace, assess
from cloud.codex.p15b.common import send
from cloud.codex.p21 import installer, packet
from cloud.codex.p21.core import (
    ZERO,
    digest,
    directory,
    disconnected,
    exact,
    file,
    load,
    need,
    save,
    sha,
    sync,
)
from cloud.codex.p23 import common, series

from . import assign, choice, lab, lock, material, witness

OUT = common.OUT
METER = witness.WITNESS
MODULES = (
    "applications.json",
    "assign.py",
    "choice.py",
    "edit.sh",
    "editor.py",
    "material.py",
    "modify.py",
    "witness.py",
)
HOST = (
    "client.py",
    "wire.py",
    "series.py",
    "counter.py",
    "distribution.py",
    "common.py",
    "plan.py",
)


def version():
    return digest(
        [
            material.version(),
            assign.APPLICATIONS,
            common.fingerprint(list(HOST)),
            {k: sha(file(material.HERE / k)) for k in MODULES},
        ]
    )


def reconstruct(job, payload, delta):
    from cloud.codex.p21 import delivery

    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        repo = Path(tmp) / "work"
        _, head = material.commits(repo, job)
        exact(head, job["head"])
        files = job["before"] | job["delta"]
        if job["reader"] != "current":
            meta = {".cairn/project.yaml": marker(material.PROJECT).decode()}
            delivery.apply(repo, meta)
            files.update(meta)
            head = delivery.capture(repo, head, 2, "Host binding")
        exact(payload["head"], head)
        if delta:
            delivery.apply(repo, delta)
            head = delivery.capture(repo, head, 3, "Submit the example and selected rule")
        exact(payload["commit"], head)
        delivery.tree(repo, files | delta)


def validate(job, payload, events):
    run = assign.actor(job)
    totals = witness.meter(run.arm, events)
    exact(payload["events"], digest(events))
    files = job["before"] | job["delta"]
    info = payload["info"]
    exact(sorted(info), sorted("route context reason shown read selected".split()))
    path = info["selected"]
    exposed = info["shown"]
    opened = info["read"]
    need(type(info["context"]) is int and 0 <= info["context"] <= 3672)
    need(
        info["route"]
        in (
            "OFF",
            "DIRECT",
            "SYMBOL",
            "AMBIGUOUS",
            "ABSENT",
            "MATCH",
            "PREVIOUS",
            "ENTRY",
            "CONTINUATION",
            "REPORT",
        )
    )
    exact(info["route"] == "OFF", not run.memory)
    if not run.memory:
        exact([exposed, opened, info["context"]], [None, None, 0])
    if exposed is not None:
        need(exposed in files and exposed.endswith(".py") and info["context"] > 0)
    if opened is not None:
        exact(exposed, opened)
    exact(
        [e["visible"] for e in events],
        [bool(info["context"]) and e["phase"] == "locate" for e in events],
    )
    manifest, note = files[packet.MANIFEST], files[choice.CARD]
    task = job["request"]
    if choice.hold(task):
        exact([opened, path, info["reason"]], [None, None, "withdrawn"])
        locate = ["end"]
    else:
        exact(opened, exposed)
        exact((path, info["reason"]), choice.decide(task, manifest, note, opened))
        locate = (["cairn_read", "read"] if opened else []) + ["read", "read", "end"]
    editing = ["read", "read", "write", "write", "end"] if path else []
    exact(
        [(e["phase"], e["tool"]) for e in events],
        [("locate", t) for t in locate] + [("first", t) for t in editing],
    )
    delta = payload["delta"]
    if path:
        series.restrict(delta, path)
        exact(delta, choice.patch(path, files[path], manifest, note))
    else:
        exact(delta, {})
    exact(payload["snapshot"], digest(common.hashes(files | delta)))
    trace = Trace.model_validate(payload["trace"])
    exact(trace.run.model_dump(mode="json"), run.model_dump(mode="json"))
    observed = assess(trace, trace.seal(), digest(delta) if delta else None)
    exact(payload["observed"], observed.model_dump(mode="json"))
    exact(
        [observed.shown, observed.detailed, observed.followed, observed.edited],
        [bool(exposed), bool(opened), bool(opened), bool(path and opened == path)],
    )
    need(not observed.verified and not observed.checks and observed.accepted is None)
    expected = (
        (["shown"] if exposed else [])
        + (["detail", "read"] if opened else [])
        + (["read", "edit"] if path else [])
    )
    frames = [fr.event for fr in trace.frames]
    exact([fr.kind for fr in frames], expected)
    if exposed:
        exact(frames[0].request, events[0]["request"])
        exact(
            [frames[0].path, frames[0].source],
            [sha(exposed.encode()), sha(files[exposed].encode())],
        )
    if opened:
        exact(
            [frames[2].path, frames[2].source],
            [sha(opened.encode()), sha(files[opened].encode())],
        )
    if path:
        exact(
            [frames[-1].path, frames[-1].before, frames[-1].after],
            [sha(path.encode()), sha(files[path].encode()), sha(delta[path].encode())],
        )
        exact([frames[-2].path, frames[-2].source], [frames[-1].path, frames[-1].before])
    reconstruct(job, payload, delta)
    return totals


def phase(child, job, report, folder):
    send(job, child.stdin)
    events = []
    accepted = None
    while True:
        entry = installer.line(child, 360)
        exact(sorted(entry), ["kind", "payload"])
        kind, data = entry["kind"], entry["payload"]
        if kind == "prior":
            need(accepted is None and not events and job["prior"] is not None)
            accepted = assign.verify_prior(job, data)
            save(folder / "receipt", data)
            send(accepted, child.stdin)
            continue
        exact(accepted is None, job["prior"] is None)
        if kind == "message":
            events.append(data)
            witness.meter(job["run"]["arm"], events, closed=False)
            report(data)
            # Confirm the durable local witness entry before returning this response.
            send(digest(data), child.stdin)
        else:
            exact(kind, "completed")
            save(folder / "events", events)
            save(folder / "payload", data)
            return events, data


def final(claim, payload, events, usage):
    return dict(
        job=claim["job"],
        result=digest(payload),
        events=digest(events),
        usage=usage,
        cumulative=claim["spent"] + usage["shadow_nusd"],
    )


def issue(folder, claim, job):
    folder.mkdir(mode=0o700)
    sync(OUT)
    save(folder / "intent", claim)
    role = "memory" if claim["cell"]["arm"] == "G" else "native"
    with witness.live(claim) as (opening, report):
        save(folder / "opening", opening)
        with lab.session(role) as (child, image):
            exact(image, lock.IMAGE)
            events, result = phase(child, job, report, folder)
        usage = validate(job, result, events)
        finish = final(claim, result, events, usage)
        seal = report({"close": finish})
    exact(witness.verify_record(METER / folder.name, claim, events, finish), seal)
    record = dict(intent=claim, end=finish, witness=seal)
    save(folder / "close", common.attested("p24-closed", record))


def read(folder, claim, job):
    directory(folder)
    used = set()

    def get(key):
        used.add(key)
        return load(folder / key, private=True)

    exact(get("intent"), claim)
    evidence = METER / folder.name
    exact(get("opening"), digest(load(evidence / "00", private=True)))
    if job["prior"]:
        assign.verify_prior(job, get("receipt"))
    events, payload = get("events"), get("payload")
    totals = validate(job, payload, events)
    finish = final(claim, payload, events, totals)
    seal = witness.verify_record(evidence, claim, events, finish)
    close = get("close")
    exact(common.attest("p24-closed", close), dict(intent=claim, end=finish, witness=seal))
    exact(sorted(used), sorted(p.name for p in folder.iterdir()))
    return digest(close), seal, finish, payload


def run(mode, *, audit):
    pins = assign.pinned()
    code = version()
    if mode == "edits":
        from . import policy

        exact(code, policy.CONTROLLER)
    for folder in (OUT, METER):
        directory(folder)
    need(audit or not Path("/labels").exists())
    schedule = assign.schedule(mode)
    spent = 0
    last = last_witness = ZERO
    rows = []
    sessions = set()
    for i, identity in enumerate(schedule, 1):
        cell = assign.cell(mode, i, identity)
        job = assign.issue(pins, cell, code)
        token = assign.actor(job).session
        need(token not in sessions)
        sessions.add(token)
        reserve = witness.guard(spent)
        claim = dict(
            cell=cell,
            job=digest(job),
            session=token,
            code=code,
            previous=last,
            last_witness=last_witness,
            spent=spent,
            reserve=reserve,
            image=lock.IMAGE,
        )
        folder = OUT / f"{i:02}"
        if not audit and not folder.exists():
            for store in (OUT, METER):
                exact(
                    sorted(p.name for p in store.iterdir()),
                    [f"{j:02}" for j in range(1, i)],
                    "GAP",
                )
            print("START", mode, i, flush=True)
            issue(folder, claim, job)
            print("CLOSED", mode, i, flush=True)
        last, last_witness, end, payload = read(folder, claim, job)
        spent = end["cumulative"]
        rows.append(
            dict(
                cell=cell,
                linked=job["prior"] is not None,
                session=token,
                usage=end["usage"],
                claim=digest(claim),
                receipt=last,
                witness=last_witness,
                brief=digest(job),
                payload=payload,
            )
        )
    for store in (OUT, METER):
        exact(
            sorted(p.name for p in store.iterdir()),
            [f"{j:02}" for j in range(1, len(schedule) + 1)],
        )
    exact(version(), code)
    exact(len(set(v["receipt"] for v in rows)), len(schedule))
    stamp = dict(
        code=code,
        positions=len(rows),
        tail=last,
        witness=last_witness,
        events=digest(rows),
        shadow=spent,
    )
    print("RECONCILED", mode, len(rows), digest(stamp), flush=True)
    return stamp, rows


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    if mode in ("checkedit", "edits"):
        run(mode, audit=False)
        return
    need(mode in ("validate", "recover"))
    stamp, rows = run("checkedit" if mode == "validate" else "edits", audit=True)
    if mode == "validate":
        print(
            "COUNTS",
            sum(r["usage"]["messages"] for r in rows),
            sum(bool(r["payload"]["delta"]) for r in rows),
            flush=True,
        )
    print("CONTROLLER", stamp["code"], flush=True)


if __name__ == "__main__":
    common.run(main)
