"""Closed-prefix reconstruction, source checks and one-way masked round boundaries."""

from pathlib import Path

from cloud.codex.p21.core import digest, directory, exact, load, need, save

from . import common, counter, demo, fleet, ordinary, pipeline, plan, release, volume

ROOT = Path("/book")
GRADES = Path("/grades")
CUT = Path("/prefix")
COLD = Path("/cold")


def stored(path):
    return load(path, private=True)


def names(path):
    directory(path)
    return sorted(p.name for p in path.iterdir())


def positions(path, n):
    exact(names(path), [f"{i:02}" for i in range(1, n + 1)], "GAP")


def assert_domains(base, witness):
    for path in (base / "runs", base / "ordinary", witness):
        directory(path)
    need(
        len({p.stat().st_ino for p in (base / "runs", base / "ordinary", witness)}) == 3,
        "ALIASED",
    )


def filled(length, ceiling):
    """Classify every existing intent before deciding if any new work is possible."""
    assert_domains(ROOT, counter.WITNESS)
    count = len(names(ROOT / "runs"))
    need(length <= count <= ceiling, "SPENT")
    positions(ROOT / "runs", count)
    positions(counter.WITNESS, count)
    n = len(names(ROOT / "ordinary"))
    need(n in (count, count - 1) and n >= length, "LOCAL_GAP")
    positions(ROOT / "ordinary", n)
    for i in range(1, count + 1):
        need("closed" in names(ROOT / "runs" / f"{i:02}"), "UNCONFIRMED")
    return count


def verify_local(record, delivery):
    exact(record["ordered"], digest(delivery))
    values = record["tests"]
    exact(len(values), len(delivery["drafts"]))
    for t in values:
        need(type(t["passed"]) is bool)
        tag = "passed" if t["passed"] else "failed"
        exact(t["outcome"], digest(dict(exit=0 if t["passed"] else 1, stats={tag: 1})))
    exact(values[-1]["tree"], delivery["result"]["end"])


def document(records, root, seeds):
    exact(len(records), 48)
    return dict(records=records, root=root, seeds=seeds, status="study")


def restore(data):
    from . import anchor

    note = stored(CUT / "handoff")
    exact(digest(note), anchor.CUT, "CHECKPOINT_PIN")
    exact(names(CUT), ["handoff"])
    exact(common.attest(volume.PURPOSE, note), data, "FOREIGN_HANDOFF")
    manifest, _ = fleet.prepare(note)
    exact(names(COLD), ["intent", "parcel", "recovery.json"])
    receipt = stored(COLD / "recovery.json")
    exact(digest(receipt), anchor.COLD, "RECEIVER_PIN")
    metrics = fleet.validate(receipt)
    exact(metrics["mode"], "cold")
    exact(
        stored(COLD / "intent"), dict(mode="cold", code=fleet.code(), manifest=digest(manifest))
    )
    exact(metrics["anchor"], digest(note))
    exact(metrics["manifest"], digest(manifest))
    exact(metrics["restored"], digest(manifest["reference"]))
    parcel = stored(COLD / "parcel")
    exact(digest(parcel), metrics["parcel"])
    recovered = volume.reopen(parcel, data["seeds"])
    exact(volume.verify(recovered, digest(note)), manifest["reference"])
    exact(recovered, note, "RESTORED_PREFIX")
    return recovered["payload"]["records"], digest(receipt)


class Ledger:
    def __init__(self, records, batch, code, earlier):
        self.records = records
        self.batch = batch
        self.code = code
        self.earlier = earlier
        self.last = None
        self.depth, self.width = release.split(batch)
        self.rows = plan.schedule(batch)
        self.schedule = plan.validate(batch, self.rows)
        self.prefix = []
        self.groups = []
        self.seals = []
        self.results = []
        self.transfer = None

    def stamp(self):
        return digest(
            dict(
                batch=self.batch,
                source=self.code,
                earlier=self.earlier,
                rows=digest(self.prefix),
                seals=self.seals,
                receiver=self.transfer,
            )
        )

    def accept(self, cell, *, launch, recheck):
        k = cell["number"]
        key = f"{k:02}"
        job, fixture, public = release.material(
            self.records, cell, self.prefix, self.code, self.transfer
        )
        base = ROOT / "runs"
        directory(base)
        folder = base / key
        args = (job, fixture, public, self.code, demo.IMAGE, self.last, self.earlier)
        if not folder.exists():
            need(launch and not recheck, "MISSING")
            # Check all three durable prefixes before allocating an isolated process.
            for domain in (ROOT / "ordinary", base, counter.WITNESS):
                positions(domain, k - 1)
            print("OFFLINE_OPEN", self.batch, k, flush=True)
            payload = pipeline.do_one(base, *args)
        else:
            payload = pipeline.check_one(folder, *args, recheck=recheck)
        path = ROOT / "ordinary" / key
        if not path.exists():
            need(launch, "MISSING_TEST")
            # This common source-only check is never substituted for V/B feedback.
            save(
                path,
                common.attested("ordinary", ordinary.verify(job, payload, public["command"])),
            )
            print("OFFLINE_CLOSED", self.batch, k, len(payload["events"]), flush=True)
        elif recheck:
            exact(
                ordinary.verify(job, payload, public["command"]),
                common.attest("ordinary", stored(path)),
                "LOCAL_RERUN",
            )
        note = stored(path)
        checks = common.attest("ordinary", note)
        verify_local(checks, payload)
        closed = digest(stored(folder / "closed"))
        self.last = payload
        return dict(job=job, row=payload, local=checks, stamp=closed, ordinary=digest(note))

    def handoff(self):
        exact((self.batch, len(self.groups), self.transfer), ("study", 3, None))
        seeds = {
            str(item["job"]["cell"]["project"]): item["job"]["seed"] for item in self.groups[0]
        }
        return document(self.prefix, self.stamp(), seeds)

    def run(self, step, *, launch=False, recheck=False):
        need(step == len(self.groups) + 1 and step <= self.depth)
        if step == 4:
            self.prefix, self.transfer = restore(self.handoff())
        high = self.width * step
        group = []
        for cell in self.rows[high - self.width : high]:
            group.append(self.accept(cell, launch=launch, recheck=recheck))
        # All groups in a block see identical visible instructions. Source
        # divergence must be fully explained by prior signed receipts.
        for j in range(0, self.width, 4):
            block = group[j : j + 4]
            exact(sorted(x["job"]["cell"]["arm"] for x in block), sorted(plan.ARMS))
            exact(len({digest(x["job"]["brief"]) for x in block}), 1)
            exact(len({digest(x["job"]["seed"]) for x in block}), 1)
            if step == 1:
                exact(len({x["row"]["claim"]["run"]["snapshot"] for x in block}), 1)
        self.groups.append(group)
        return group

    def apply(self, step, *, write=False):
        exact(len(self.groups), step)
        exact(len(self.seals), step - 1)
        group = self.groups[-1]
        results, proof = unlock(group, str(step))
        handovers = [
            release.snapshot(input, marks) for input, marks in zip(group, results, strict=True)
        ]
        data = dict(
            step=step,
            prior=self.stamp(),
            proof=proof,
            grades=digest(results),
            entries=digest(handovers),
        )
        path = ROOT / "rounds" / str(step)
        if write:
            save(path, common.attested("round", data))
        note = stored(path)
        exact(common.attest("round", note), data, "ROUND_MISMATCH")
        self.prefix.extend(handovers)
        self.results.extend(results)
        self.seals.append(digest(note))

    def replay(self, steps, *, recheck=False):
        for i in range(1, steps + 1):
            self.run(i, recheck=recheck)
            self.apply(i)
        exact(names(ROOT / "rounds"), [str(i) for i in range(1, steps + 1)])

    def all(self):
        items = [v for group in self.groups for v in group]
        n = plan.BATCHES[self.batch]
        exact(
            [len(items), len(self.prefix), len(self.results), len(self.seals)],
            [n, n, n, self.depth],
        )
        exact(len({d["stamp"] for d in items}), n)
        exact(len({d["job"]["identity"] for d in items}), n)
        return items


def mask(group, label):
    keypath = ROOT / "keys" / label
    target = ROOT / "packets" / label
    need(not names(target) and not keypath.exists(), "ALREADY_MASKED")
    key, packet = release.mask(group)
    # This private side table never enters a grading process.
    save(keypath, key)
    save(target / "packet", packet)
    print("MASKED", len(packet["payload"]), digest(packet), flush=True)


def unlock(group, label):
    second = label == "again"
    path = ROOT / "packets" / label
    exact(names(path), ["packet"])
    packet = stored(path / "packet")
    desk = GRADES / label
    exact(names(desk), ["intent", "signed"])
    exact(stored(desk / "intent"), dict(commitment=digest(packet), independent=second))
    marks = stored(desk / "signed")
    key = stored(ROOT / "keys" / label)
    results = release.unlock(group, key, packet, marks, second=second)
    return results, digest([key, packet, marks])
