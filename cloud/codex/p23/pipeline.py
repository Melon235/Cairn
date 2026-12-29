"""One irreversible local opening per rehearsal cell. Partial work never auto-replays."""

import re
import tempfile
import time
from pathlib import Path

from cairn.binding import marker
from cairn.context import TaskScope
from cairn.git import git
from cairn.safety import canonical
from cairn_continuity.handover import Change, Receipt, concepts
from cairn_continuity.use import Run, Trace, assess
from cloud.codex.p15b.common import send
from cloud.codex.p21 import installer, packet
from cloud.codex.p21.core import ZERO, digest, directory, exact, load, need, save, sha, sync

from . import assessment, common, counter, lab, plan, series

SOURCE = ("client.py", "counter.py", "series.py", "lab.py", "wire.py", "pipeline.py")
HISTORIC = "Historic ceiling policy for loader configuration. Raise nonpositive values to one."


def history_commit(job):
    """Reconstruct the practice handoff on the custodian's side."""
    from cloud.codex.p21 import delivery

    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        repo = Path(tmp)
        git(repo, "init", "-q", "-b", "fixture")
        path = series.step(job["brief"])
        files = job["seed"].copy()
        files[path] = "def main():\n    raise SystemExit(2)\n"
        delivery.apply(repo, files)
        seed = delivery.capture(repo, "", 0, "Initial application")
        delivery.apply(repo, {".cairn/project.yaml": marker("workshop").decode()})
        now = delivery.capture(repo, seed, 1, "Historic policy")
        delivery.apply(repo, {path: job["seed"][path]})
        return delivery.capture(repo, now, 2, "Historic release")


def prior(job):
    cell = job["cell"]
    if cell["arm"] not in "GB":
        return None
    if series.prelude(cell):
        path = series.step(job["brief"])
        delta = {path: job["seed"][path]}
        commit = history_commit(job)
        ok = True
        text = HISTORIC
        step = 1
    elif job["history"]:
        last = job["history"][-1]
        path = series.step(last["brief"])
        delta = last["delta"]
        commit = last["commit"]
        ok = last["passed"]
        text = last["brief"]["request"]
        step = cell["step"] - 1
    else:
        return None
    return Receipt(
        batch=cell["batch"],
        line=series.line(cell),
        arm="G",
        step=step,
        project="workshop",
        workspace="p17",
        scope_sha256=sha(canonical(TaskScope())),
        commit=commit,
        result="ACCEPTED" if ok else "FAILED",
        delivery_sha256=digest(delta),
        topics=concepts(text),
        changes=(Change(path=path, content=sha(delta[path].encode())),),
        primary=path if ok else None,
    ).model_dump(mode="json")


def next_claim(job, image, code, previous, earlier):
    run = series.describe(job)
    cell = job["cell"]
    last = previous["closed"] if previous else None
    spent = last["cumulative"] if last else 0
    exact(cell["number"], previous["claim"]["cell"]["number"] + 1 if previous else 1)
    reserve = counter.guard(cell["batch"], spent, earlier)
    return dict(
        cell=cell,
        run=run,
        image=image,
        version=code,
        previous=digest(previous) if last else ZERO,
        last_witness=previous["witness"] if last else ZERO,
        spent=spent,
        earlier=earlier,
        reserve=reserve,
        policy=plan.DOMAIN,
    )


def check_trace(job, events, drafts, note):
    run = Run.model_validate(series.describe(job))
    exact(note["events"], digest(events))
    trace = Trace.model_validate(note["trace"])
    need(trace.run == run)
    path = series.step(job["brief"])
    files = series.inputs(job["seed"], job["brief"], job["history"])
    exact(note["base"], drafts[0]["base"])
    need(
        re.fullmatch("[0-9a-f]{40}", note["base"])
        and re.fullmatch("[0-9a-f]{40}", note["commit"])
    )
    need(note["commit"] != note["base"])
    info = note["selection"]
    need(type(info["context"]) is int and 0 <= info["context"] <= 3672)
    if not run.memory:
        exact(info, dict(route="OFF", context=0, matched=False, opened=None))
    if info["opened"]:
        (opened,) = [p for p in files if sha(p.encode()) == info["opened"][0]]
        from cloud.codex.p22.opening import receipt

        exact(receipt(opened, files[opened].encode(), info["opened"][2]), info["opened"])
        exact(info["matched"], opened == path)
    edits = [f for f in trace.frames if f.event.kind == "edit"]
    checks = [f.event for f in trace.frames if f.event.kind == "check"]
    exact(len(edits), len(drafts))
    exact(len(checks), len(drafts) if run.verification else 0)
    for i, (frame, draft) in enumerate(zip(edits, drafts, strict=True)):
        delta = draft["delta"]
        series.restrict(delta, path)
        exact(frame.event.before, sha(files[path].encode()))
        exact(frame.event.path, sha(path.encode()))
        exact(frame.event.after, sha(delta[path].encode()))
        exact(frame.event.artifact, digest(delta))
        exact(draft["base"], note["base"])
        exact(draft["trace"], Trace(run=run, frames=trace.frames[: frame.ordinal]).seal())
        files.update(delta)
        if run.verification:
            exact(checks[i].response, digest([draft["trace"], draft["check"]]))
            exact(checks[i].passed, draft["check"]["example"])
        else:
            exact(draft["check"], None)
    exact(note["end"], digest(common.hashes(files)))
    result = assess(trace, trace.seal(), digest(drafts[-1]["delta"]))
    exact(result.model_dump(mode="json"), note["observed"])
    exact(result.followed, info["opened"] is not None)
    exact(result.edited, info["matched"])
    need(not result.stale)
    exact(len(drafts), 2 if run.verification and not drafts[0]["check"]["example"] else 1)


class Exchange:
    def __init__(self, job, fixture, example, directory, report):
        self.job = job
        self.fixture = fixture
        self.example = example
        self.path = series.step(job["brief"])
        self.run = Run.model_validate(series.describe(job))
        self.directory = directory
        self.report = report
        self.events = []
        self.drafts = []
        self.expected = prior(job)
        self.ack = None
        self.pending = None
        self.files = series.inputs(job["seed"], job["brief"], job["history"])

    def handle(self, kind, data):
        if kind == "prior":
            need(self.expected and not self.events and self.ack is None)
            exact(data, self.expected, "STALE")
            self.ack = common.attested("prior", dict(run=self.run.session, value=data))
            save(self.directory / "prior", self.ack)
            return sha(canonical(data))
        exact(self.expected is None, self.ack is None)
        if kind == "message":
            self.events.append(data)
            counter.meter(self.run.arm, self.events, closed=False)
            witness = self.report(data)
            save(
                self.directory / f"event{len(self.events):02}",
                dict(event=data, receipt=witness),
            )
            return digest(data)
        if kind == "script":
            need(self.events and self.events[-1]["tool"] == "read" and self.pending is None)
            again = bool(self.drafts)
            if again:
                need(
                    len(self.drafts) == 1
                    and self.run.verification
                    and not self.drafts[0]["check"]["example"]
                )
            label = "revise" if again else "first"
            exact([self.events[-1]["phase"], self.events[-1]["index"]], [label, 2])
            exact(
                data,
                dict(phase=label, path=self.path, source=sha(self.files[self.path].encode())),
            )
            self.pending = {
                packet.SPECIMEN: self.fixture["test"],
                self.path: self.fixture["revision" if again else "first"],
            }
            return self.pending
        exact(kind, "draft")
        need(self.events[-1]["tool"] == "end" and self.pending is not None)
        exact(data["sequence"], len(self.drafts) + 1)
        exact(data["delta"], self.pending, "DELIVERY_BYTES")
        series.restrict(self.pending, self.path)
        self.files.update(self.pending)
        dest = self.directory / str(data["sequence"])
        save(dest, data)
        self.pending = None
        check = None
        answer = {"sealed": True}
        if self.run.verification:
            check = assessment.development(self.files, self.example)
            answer = dict(
                artifact=digest(data["delta"]),
                example=check["example"],
                receipt=digest([data["trace"], check]),
            )
            save(dest.with_suffix(".feedback"), check)
        self.drafts.append(dict(**data, check=check))
        return answer

    def session(self, child):
        send(self.job, child.stdin)
        started = time.monotonic()
        while True:
            incoming = installer.line(child, 230)
            need(time.monotonic() - started < plan.LIMITS["seconds"], "WALL")
            exact(sorted(incoming), ["kind", "payload"])
            kind, data = incoming["kind"], incoming["payload"]
            if kind == "completed":
                need(self.pending is None and self.drafts)
                check_trace(self.job, self.events, self.drafts, data)
                return data
            send(self.handle(kind, data), child.stdin)


def do_one(base, job, fixture, public, code, expected_image, previous, earlier=0):
    cell = job["cell"]
    n = cell["number"]
    directory(base)
    exact(sorted(p.name for p in base.iterdir()), [f"{i:02}" for i in range(1, n)], "SPENT")
    role = "memory" if cell["arm"] in "GB" else "native"
    # Provisioning failures before READY have no run identity and cannot consume a slot.
    with lab.session(role) as (child, image):
        if expected_image:
            exact(image, expected_image, "IMAGE")
        claim = next_claim(job, image, code, previous, earlier)
        folder = base / f"{n:02}"
        folder.mkdir(mode=0o700)
        sync(base)
        save(folder / "claim", claim)
        with counter.live(claim) as (root, report):
            loop = Exchange(job, fixture, public, folder, report)
            result = loop.session(child)
            events = loop.events
            usage = counter.meter(cell["arm"], events)
            body = dict(
                claim=claim,
                first=root,
                prior=loop.ack,
                drafts=loop.drafts,
                result=result,
                events=events,
            )
            close = dict(
                usage=usage,
                cumulative=claim["spent"] + usage["shadow_nusd"],
                events=digest(events),
                body=digest(body),
            )
            tip = report(dict(close=close))
            payload = dict(**body, closed=close, witness=tip)
            save(folder / "received", payload)
    # A close is usable only after both processes and the disposable DB stopped.
    signed = common.attested("closed", payload)
    save(folder / "closed", signed)
    exact(check_one(folder, job, fixture, public, code, image, previous, earlier), payload)
    return payload


def check_one(folder, job, fixture, public, code, image, previous, earlier=0, *, recheck=False):
    directory(folder)

    def stored(name):
        return load(folder / name, private=True)

    item = common.attest("closed", stored("closed"))
    claim = next_claim(job, image, code, previous, earlier)
    exact(stored("claim"), claim)
    exact(item["claim"], claim)
    exact(stored("received"), item)
    n = claim["cell"]["number"]
    counter_dir = counter.WITNESS / f"{n:02}"
    events, close = item["events"], item["closed"]
    exact(item["witness"], counter.verify_record(counter_dir, claim, events, close))
    exact(item["first"], digest(load(counter_dir / "00", private=True)))
    names = {"claim", "received", "closed"}
    for i, event in enumerate(events, 1):
        name = f"event{i:02}"
        names.add(name)
        proof = load(counter_dir / f"{i:02}", private=True)
        exact(stored(name), dict(event=event, receipt=digest(proof)))
    usage = counter.meter(claim["cell"]["arm"], events)
    body = {k: v for k, v in item.items() if k not in ("witness", "closed")}
    exact(
        close,
        dict(
            usage=usage,
            cumulative=claim["spent"] + usage["shadow_nusd"],
            events=digest(events),
            body=digest(body),
        ),
    )
    last = prior(job)
    if last is not None:
        names.add("prior")
        exact(item["prior"], stored("prior"))
        exact(common.attest("prior", item["prior"]), dict(run=job["identity"], value=last))
    else:
        exact(item["prior"], None)
    path = series.step(job["brief"])
    files = series.inputs(job["seed"], job["brief"], job["history"])
    for i, d in enumerate(item["drafts"], 1):
        names.add(str(i))
        exact(d["sequence"], i)
        exact(stored(str(i)), {k: v for k, v in d.items() if k != "check"})
        expected = fixture["first" if i == 1 else "revision"]
        exact(d["delta"], {path: expected, packet.SPECIMEN: fixture["test"]})
        files.update(d["delta"])
        if d["check"] is not None:
            names.add(f"{i}.feedback")
            exact(d["check"], stored(f"{i}.feedback"))
            if recheck:
                exact(assessment.development(files, public), d["check"])
    exact(sorted(p.name for p in folder.iterdir()), sorted(names))
    check_trace(job, events, item["drafts"], item["result"])
    return item
