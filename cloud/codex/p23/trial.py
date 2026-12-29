"""Administrative entry points for a disconnected, single-file-at-a-time rehearsal."""

import sys
from pathlib import Path

from cloud.codex.p21.core import HASH, digest, disconnected, exact, file, load, need, save, sha

from . import (
    anchor,
    ask,
    book,
    common,
    compat,
    custody,
    demo,
    deployment,
    diagnostic,
    fleet,
    interrupt,
    matrix,
    pairs,
    plan,
    release,
    volume,
)

SOURCES = (
    "trial.py",
    "trial.sh",
    "round.sh",
    "book.py",
    "blind.py",
    "release.py",
    "ordinary.py",
    "render.py",
    "matrix.py",
    "deployment.py",
    "diagnostic.py",
    "compat.py",
    "compat.sh",
    "interrupt.py",
    "interrupt.sh",
)
EVIDENCE = (
    "baseline",
    "interruptions",
    "orders",
    "four",
    "optional",
    "probes",
    "mechanism",
    "readiness",
    "drills",
    "probe",
    "rebuild",
)


def pinned(name):
    path = common.HERE / (name + ".json")
    exact(sha(file(path)), getattr(anchor, name.upper()), "ANCHOR")
    return load(path)


def identity():
    prior = {k: digest(pinned(k)) for k in EVIDENCE}
    diagnostic.validate(pinned("mechanism"))
    ask.summary(pinned("optional"))
    compat.verified(pinned("baseline"), "base")
    interrupt.check(pinned("interruptions"))
    exact(pinned("four")["version"], demo.identity())
    return digest(
        [
            prior,
            pairs.version(),
            deployment.public(),
            custody.policy(),
            demo.identity(),
            release.PROJECTED,
            common.fingerprint(SOURCES),
        ]
    )


def verified(note, batch, code, earlier):
    data = common.attest("summary", note)
    exact(
        sorted(data),
        sorted(
            "mode code batch earlier schedule complete calibration rounds root witness settlement rejudgment records metrics restored repeated compatibility".split()
        ),
    )
    exact(
        [data["mode"], data["code"], data["batch"], data["earlier"]],
        [matrix.OFFLINE, code, batch, earlier],
    )
    exact(data["calibration"], digest(pinned("practice")) if batch == "study" else None)
    exact(data["complete"], True)
    exact(data["schedule"], plan.validate(batch, plan.schedule(batch)))
    need(all(HASH.fullmatch(data[k]) for k in ("root", "witness", "settlement", "rejudgment")))
    exact(len(set(data["rounds"])), release.split(batch)[0])
    exact(len(data["rounds"]), release.split(batch)[0])
    need(all(HASH.fullmatch(d) for d in data["rounds"]))
    exact(data["metrics"], matrix.summarize(data["records"], batch, earlier))
    exact(data["repeated"], data["metrics"]["totals"]["drafts"])
    exact(compat.verified(data["compatibility"], batch)["submissions"], data["repeated"])
    if batch == "practice":
        exact(data["restored"], None)
    else:
        receipt = pinned("cold")
        exact(data["restored"], digest(receipt), "RECEIVER")
        verified_cold = fleet.validate(receipt)
        exact(verified_cold["mode"], "cold")
        exact(verified_cold["anchor"], anchor.CUT, "PREFIX")
    return data


def accounting(ledger):
    items = ledger.all()
    rows = [matrix.observation(x, y) for x, y in zip(items, ledger.results, strict=True)]
    metrics = matrix.summarize(rows, ledger.batch, ledger.earlier)
    exact(metrics["shadow_nusd"], ledger.last["closed"]["cumulative"])
    exact(len({row["closure"] for row in rows}), len(rows))
    return dict(
        mode=matrix.OFFLINE,
        code=ledger.code,
        batch=ledger.batch,
        earlier=ledger.earlier,
        calibration=digest(pinned("practice")) if ledger.batch == "study" else None,
        schedule=ledger.schedule,
        rounds=ledger.seals,
        root=ledger.stamp(),
        witness=ledger.last["witness"],
        records=rows,
        metrics=metrics,
        restored=ledger.transfer,
    )


def settle(ledger, mode):
    payload = accounting(ledger)
    path = book.ROOT / "settlement"
    if mode == "settle":
        save(path, common.attested("settlement", payload))
    locked = book.stored(path)
    exact(common.attest("settlement", locked), payload, "METER_CHANGED")
    group = ledger.all()
    if mode == "settle":
        print("SETTLED", ledger.batch, len(group), digest(locked), flush=True)
        book.mask(group, "again")
        return
    results, stamp = book.unlock(group, "again")
    exact(results, ledger.results, "SECOND_VERDICT")
    report_dir = Path("/conform")
    exact(book.names(report_dir), ["intent", "result"])
    exact(
        book.stored(report_dir / "intent"), dict(phase=ledger.batch, code=compat.instructions())
    )
    suite = book.stored(report_dir / "result")
    compat.verified(suite, ledger.batch)
    seen = book.stored(book.GRADES / "again" / "signed")
    exact(suite["payload"]["verdict"], digest(seen), "WRONG_REJUDGE")
    wheels = {e["wheel"] for marks in results for e in marks}
    exact(len(wheels), compat.verified(suite, ledger.batch)["packages"])
    base_alias = book.stored(book.ROOT / "packets" / "again" / "packet")["payload"]
    for index in range(1, ledger.depth + 1):
        primary = book.stored(book.ROOT / "packets" / str(index) / "packet")["payload"]
        need(set(base_alias).isdisjoint(primary), "ALIAS_REUSE")
    data = dict(
        **payload,
        complete=True,
        settlement=digest(locked),
        rejudgment=stamp,
        repeated=sum(len(xs) for xs in results),
        compatibility=suite,
    )
    report = book.ROOT / "summary"
    if mode == "close":
        save(report, common.attested("summary", data))
    note = book.stored(report)
    exact(verified(note, ledger.batch, ledger.code, ledger.earlier), data)
    if mode == "audit":
        exact(pinned(ledger.batch), note)
    exact(
        book.names(book.ROOT / "keys"), [*(str(i) for i in range(1, ledger.depth + 1)), "again"]
    )
    exact(
        book.names(book.ROOT),
        sorted("keys ordinary packets rounds runs settlement summary".split()),
    )
    print("RECONCILED", ledger.batch, len(group), data["repeated"], digest(note), flush=True)


def handoff(ledger):
    note = common.attested(volume.PURPOSE, ledger.handoff())
    manifest, blob = fleet.prepare(note)
    exact(manifest["reference"]["count"], 48)
    exact(len(manifest["reference"]["trees"]), 16)
    need(len(blob) <= volume.MAX)
    exact(book.names(book.CUT), [])
    save(book.CUT / "handoff", note)
    print("CHECKPOINT", 48, 16, digest(note), flush=True)


def configuration():
    (batch,) = [v for v in plan.BATCHES if Path("/" + v).is_dir()]
    (step,) = [v for v in range(5) if Path("/round" + str(v)).is_dir()]
    return batch, step


def execute(mode):
    disconnected()
    batch, step = configuration()
    run = mode in ("practice", "initial", "continue")
    if run:
        exact(
            mode, "practice" if batch == "practice" else "continue" if step == 4 else "initial"
        )
    exact(Path("/hub").exists(), run)
    need(
        not any(
            Path(p).exists() for p in ("/vault/judge", "/anonymous", "/ops/authority", "/ipc")
        )
    )
    exact(
        sorted(p.name for p in common.VAULT.iterdir()), ["participant", "public", "responder"]
    )
    code = identity()
    records = custody.pinned()
    release.publication(records)
    earlier = 0
    if batch == "study":
        note = book.stored(Path("/calibration/summary"))
        exact(note, pinned("practice"), "CALIBRATION")
        earlier = verified(note, "practice", code, 0)["metrics"]["shadow_nusd"]
    ledger = book.Ledger(records, batch, code, earlier)
    n = plan.BATCHES[batch]
    if mode == "check":
        exact(step, 0)
        exact(book.filled(0, 0), 0)
        exact(book.names(book.ROOT / "rounds"), [])
        exact(book.names(book.ROOT / "keys"), [])
        exact(book.names(book.ROOT), sorted("keys ordinary packets rounds runs".split()))
        labels = [*(str(i) for i in range(1, ledger.depth + 1)), "again"]
        for folder in (book.ROOT / "packets", book.GRADES):
            exact(book.names(folder), labels)
            for v in labels:
                exact(book.names(folder / v), [])
        print("EMPTY_REHEARSAL", batch, n, code, flush=True)
    elif step:
        need(1 <= step <= ledger.depth)
        top = step * ledger.width
        count = book.filled(top - ledger.width if run else top, top)
        if run:
            need(count < top or len(book.names(book.ROOT / "ordinary")) < top, "SPENT")
        label = str(step)
        ledger.replay(step - 1)
        if run:
            need(
                not book.names(book.ROOT / "packets" / label)
                and not book.names(book.GRADES / label),
                "EARLY_GRADE",
            )
            need(not (book.ROOT / "keys" / label).exists(), "EARLY_MASK")
            exact(len(book.names(book.ROOT / "keys")), step - 1)
        group = ledger.run(step, launch=run)
        exact(book.filled(top, top), top)
        if run or mode == "mask":
            book.mask(group, label)
        else:
            exact(mode, "seal")
            ledger.apply(step, write=True)
            print("ROUND_LOCKED", step, len(ledger.prefix), ledger.stamp(), flush=True)
    elif mode == "handoff":
        exact(batch, "study")
        exact(book.filled(48, 48), 48)
        ledger.replay(3)
        handoff(ledger)
    else:
        need(mode in ("audit", "settle", "close"))
        exact(book.filled(n, n), n)
        ledger.replay(ledger.depth, recheck=mode == "settle")
        settle(ledger, mode)
    exact(identity(), code, "PROGRAM_CHANGED")


if __name__ == "__main__":
    common.run(lambda: execute(sys.argv[1]))
