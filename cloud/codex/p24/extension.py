"""A supplemental offline tranche for the 18 undelivered conditions only."""

import sys
from contextlib import ExitStack
from pathlib import Path

from cloud.codex.p15b.common import PATH
from cloud.codex.p21.core import (
    ZERO,
    digest,
    disconnected,
    exact,
    file,
    load,
    need,
    save,
    sha,
    sync,
)
from cloud.codex.p22 import reap
from cloud.codex.p23 import common

from . import (
    assign,
    lab,
    lock,
    material,
    modify,
    plan,
    policy,
    verdict,
    witness,
)
from . import (
    retirement as incident,
)

COMPLETED = Path("/completed")
MODULE = "cloud.codex.p24.extension"


def version():
    exact(modify.version(), policy.CONTROLLER)
    exact(verdict.version(), policy.GRADER)
    return digest(
        [
            policy.CONTROLLER,
            policy.GRADER,
            {
                k: sha(file(material.HERE / k))
                for k in ("retirement.py", "extension.py", "extension.sh")
            },
        ]
    )


def tranche():
    from . import amendment

    exact(version(), amendment.SUPPLEMENT)
    return digest(["p24-undelivered-only", amendment.SUPPLEMENT, amendment.RETIRED])


def more(spent):
    # Retiring an unconsumed token does not free its worst-case reservation.
    exact(witness.guard(spent + plan.RESERVE), plan.RESERVE)
    return witness.guard(spent)


def permit(folder, claim, job):
    n = claim["cell"]["number"]
    need(incident.PREFIX < n <= 96 and not Path("/labels").exists())
    exact(claim["code"], tranche())
    exact(claim["reserve"], more(claim["spent"]))
    exact(claim["job"], digest(job))
    exact(claim["session"], assign.actor(job).session)
    need(folder == modify.OUT / f"{n:02}")
    for view in (modify.OUT, modify.METER):
        incident.listing(view, incident.positions(n - 1))


def deliver(folder, claim, job):
    """Provisioning a disconnected client can fail without consuming a session."""
    permit(folder, claim, job)
    role = "memory" if claim["cell"]["arm"] == "G" else "native"
    with ExitStack() as counters:
        with lab.session(role) as (child, image):
            exact(image, lock.IMAGE)
            permit(folder, claim, job)
            folder.mkdir(mode=0o700)
            sync(modify.OUT)
            save(folder / "intent", claim)
            opening, report = counters.enter_context(witness.live(claim))
            save(folder / "opening", opening)
            events, result = modify.phase(child, job, report, folder)
        usage = modify.validate(job, result, events)
        end = modify.final(claim, result, events, usage)
        more(end["cumulative"])
        seal = report(dict(close=end))
    exact(witness.verify_record(modify.METER / folder.name, claim, events, end), seal)
    save(
        folder / "close",
        common.attested("p24-closed", dict(intent=claim, end=end, witness=seal)),
    )


def work(mode):
    incident.prefix_source()
    code = version()
    limited = mode in ("retire", "inspect")
    if limited:
        for root in (modify.OUT, modify.METER):
            incident.listing(root, incident.positions(incident.PREFIX))
        need(not Path("/hub").exists())
    if mode in ("retire", "inspect", "extend", "finish", "reconcile"):
        need(not any(Path("/" + p).exists() for p in ("labels", "grade", "repeat", "builders")))
    pins = assign.pinned()
    spent = 0
    last = parallel = previous = ZERO
    seen = set()
    rows = []
    cuts = []
    for n, triple in enumerate(plan.edits(), 1):
        if n == incident.STOPPED:
            retired = incident.verify(pins, last, parallel, spent, create=mode == "retire")
            need(retired not in seen)
            seen.add(retired)
            if limited:
                exact(version(), code)
                print("PREFIX_VERIFIED", len(rows), code, flush=True)
                return None
            extra = tranche()
        controller = policy.CONTROLLER if n <= incident.PREFIX else extra
        cell = assign.cell("edits", n, triple)
        job = assign.issue(pins, cell, controller)
        token = assign.actor(job).session
        need(token not in seen, "DUPLICATE")
        seen.add(token)
        reserve = witness.guard(spent) if n <= incident.PREFIX else more(spent)
        claim = dict(
            cell=cell,
            job=digest(job),
            session=token,
            code=controller,
            previous=last,
            last_witness=parallel,
            spent=spent,
            reserve=reserve,
            image=lock.IMAGE,
        )
        folder = modify.OUT / f"{n:02}"
        if not folder.exists():
            need(mode == "extend" and n > incident.PREFIX, "INCOMPLETE")
            print("PREPARE", n, flush=True)
            deliver(folder, claim, job)
            print("CLOSED", n, flush=True)
        last, parallel, end, payload = modify.read(folder, claim, job)
        spent = end["cumulative"]
        exact([end["usage"][k] for k in ("actual_nusd", "provider_requests")], [0, 0])
        rows.append(
            dict(
                cell=cell,
                linked=job["prior"] is not None,
                session=token,
                usage=end["usage"],
                claim=digest(claim),
                receipt=last,
                witness=parallel,
                brief=digest(job),
                payload=payload,
            )
        )
        if n in (24, 48, 72):
            anchor = incident.anchor(n, previous, last, parallel, spent)
            cuts.append(anchor)
            previous = digest(anchor)
    for root in (modify.OUT, modify.METER):
        incident.listing(root, incident.positions(96))
    incident.prefix_source()
    exact([version(), len(rows), len(seen)], [code, 96, 97])
    for key in ("session", "receipt", "witness", "claim"):
        exact(len({r[key] for r in rows}), 96)
    more(spent)
    stamp = dict(
        code=policy.CONTROLLER,
        supplement=extra,
        positions=len(rows),
        tail=last,
        witness=parallel,
        events=digest(rows),
        shadow=spent,
        held=plan.RESERVE,
    )
    print("RECONCILED", len(rows), digest(stamp), flush=True)
    return stamp, rows, cuts


def checkpoint(stamp, cuts, create):
    from . import amendment

    value = dict(runs=stamp, prefixes=cuts, retired=amendment.RETIRED)
    path = COMPLETED / "checkpoints.json"
    if not path.exists():
        need(create)
        incident.listing(COMPLETED, [])
        save(path, common.attested("p24-continuation", value))
    incident.listing(COMPLETED, ["checkpoints.json"])
    evidence = load(path, private=True)
    exact(common.attest("p24-continuation", evidence), value)
    print("COMPLETE", digest(evidence), flush=True)


def grade(mode, stamp, rows):
    """Reuse both original graders, including the randomized order and the reverse run."""
    from . import effect

    pins = assign.pinned()
    one = verdict.judge(Path("/grade"), rows, pins, stamp, create=mode == "assess")
    print("FIRST", one[0], flush=True)
    if mode == "assess":
        return
    two = verdict.judge(
        Path("/repeat"), rows, pins, stamp, first=one[0], create=mode == "repeat"
    )
    results = verdict.compare_passes(one, two)
    print("SECOND", two[0], flush=True)
    if mode == "repeat":
        return
    exact(mode, "audit")
    public = [
        verdict.observation(pins, row, result)
        for row, result in zip(rows, results, strict=True)
    ]
    totals = effect.summarize(public)
    exact(totals["usage"]["shadow_nusd"], stamp["shadow"])
    exact(tranche(), stamp["supplement"])
    note = dict(
        grade=policy.GRADER,
        runs=stamp,
        applications=assign.APPLICATIONS,
        first=one[0],
        second=two[0],
        rows=public,
        summary=totals,
    )
    path = Path("/report/edits.json")
    if not path.exists():
        save(path, common.attested("p24-edits", note))
    record = load(path, private=True)
    exact(common.attest("p24-edits", record), note)
    print("AUDITED", len(rows), digest(record), flush=True)


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(
        mode
        in ("retire", "inspect", "extend", "finish", "reconcile", "assess", "repeat", "audit")
    )
    result = work(mode)
    if result is None or mode == "extend":
        return
    stamp, rows, cuts = result
    checkpoint(stamp, cuts, mode == "finish")
    if mode in ("assess", "repeat", "audit"):
        grade(mode, stamp, rows)


if __name__ == "__main__":
    if sys.argv[1:2] == ["supervise"]:
        raise SystemExit(
            reap.run(
                [sys.executable, "-B", "-m", MODULE, "relay", *sys.argv[2:]], {"PATH": PATH}
            )
        )
    if sys.argv[1:2] == ["relay"]:
        lab.ALLOWED = {"extend": "extension"}
        common.run(lambda: lab.relay(sys.argv[2:]))
    else:
        common.run(main)
