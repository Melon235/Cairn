"""Construct equal application snapshots. No expected action travels with a work order."""

from pathlib import Path

from cairn.context import TaskScope
from cairn.safety import canonical, normalized
from cairn_continuity.handover import Change, Receipt, concepts
from cairn_continuity.use import Run
from cloud.codex.p21 import packet
from cloud.codex.p21.core import digest, exact, load, need, sha
from cloud.codex.p23 import common

from . import choice, material, plan

APPLICATIONS = "394974df7ac6c64707707cd1b2e4cf879e0e87a6f987d98c6aec4868255e79a5"
PROBE = ("candidate", "previous", "unlinked", "current", "candidate")


def pinned():
    note = load(material.HERE / "applications.json")
    exact(digest(note), APPLICATIONS)
    proof = common.attest("p24-programs", note)
    exact(proof["version"], material.version())
    exact(proof["inputs"], material.INPUTS)
    return proof["projects"]


def data(pins, project, kind):
    need(kind in material.ROLES)
    path = Path("/" + kind) / str(project)
    value = load(path, private=True)
    exact(digest(value), pins[str(project)][kind])
    return value


def schedule(mode):
    if mode == "edits":
        return plan.edits()
    exact(mode, "checkedit")
    return [(1, "probe" + str(i), reader) for i, reader in enumerate(PROBE, 1)]


def probe(files, i):
    card, options = choice.board(files[packet.MANIFEST], files[choice.CARD])
    paths = sorted(options)
    return [
        "Resume the last session.",
        "Locate rule.py",
        f"Read {paths[0]}:5",
        "Locate " + options[paths[1]]["symbol"],
        "Revoked. Stop and wait.",
    ][i - 1]


def cell(mode, number, identity):
    project, kind, reader = identity
    need(type(number) is int and 1 <= number <= len(schedule(mode)))
    exact(identity, schedule(mode)[number - 1])
    return dict(
        batch=mode,
        number=number,
        project=project,
        kind=kind,
        reader=reader,
        arm="N" if reader == "current" else "G",
    )


def issue(pins, item, code):
    p = item["project"]
    inputs = data(pins, p, "subjects")
    info = pins[str(p)]
    files = inputs["before"] | inputs["delta"]
    snapshot = digest(common.hashes(files))
    exact(snapshot, info["visible"])
    if item["batch"] == "checkedit":
        request = probe(files, item["number"])
    else:
        j = plan.QUERIES.index(item["kind"])
        request = inputs["tasks"][j]
        exact(digest(request), info["tasks"][j])
    prior = None
    if item["reader"] in ("candidate", "previous") and item["kind"] != "first":
        prior = data(pins, p, "prior")
    session = digest(["p24-offline", code, item])
    run = Run(
        session=session,
        arm=item["arm"],
        snapshot=snapshot,
        material=digest([snapshot, request]),
    )
    return dict(
        run=run.model_dump(mode="json"),
        line="l" + session[:16],
        before=inputs["before"],
        delta=inputs["delta"],
        head=info["commit"],
        prior=prior,
        reader=item["reader"],
        request=request,
        ticket=[sha(canonical(request)), sha(normalized(request).encode())],
    )


def actor(job):
    run = Run.model_validate(job["run"])
    need(job["reader"] in plan.ARMS)
    exact(run.memory, job["reader"] != "current")
    exact(run.snapshot, digest(common.hashes(job["before"] | job["delta"])))
    exact(run.material, digest([run.snapshot, job["request"]]))
    exact(
        job["ticket"],
        [sha(canonical(job["request"])), sha(normalized(job["request"]).encode())],
    )
    exact(job["line"], "l" + run.session[:16])
    need(job["prior"] is None or job["reader"] in ("candidate", "previous"))
    return run


def expected(job):
    entry = job["prior"]
    need(entry and entry["primary"] in job["delta"])
    return Receipt(
        batch="p24",
        line=job["line"],
        arm="G",
        step=1,
        project=material.PROJECT,
        workspace="p17",
        scope_sha256=sha(canonical(TaskScope())),
        commit=job["head"],
        result="ACCEPTED",
        delivery_sha256=digest(job["delta"]),
        topics=concepts(entry["task"]),
        changes=tuple(
            Change(path=p, content=sha(v.encode())) for p, v in sorted(job["delta"].items())
        ),
        primary=entry["primary"],
    )


def verify_prior(job, payload):
    answer = expected(job)
    exact(payload, answer.model_dump(mode="json"))
    return sha(canonical(answer))
