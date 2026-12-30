"""One installed image and database per file set. Refuse to issue an unclosed job twice."""

import sys
from pathlib import Path

from cloud.codex.p15b.common import send
from cloud.codex.p21 import installer
from cloud.codex.p21.core import (
    ROOT,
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
from cloud.codex.p23 import common, mechanism, probes

from . import lab, plan

HERE = Path(__file__).resolve().parent
MODULES = ("install.py", "lab.py", "lab.sh", "measure.py", "observe.py", "plan.py")


def source():
    files = sorted((ROOT / "src/cairn_navigation").rglob("*.py"))
    need(len(files) >= 6)
    return digest({str(p.relative_to(ROOT)): sha(file(p)) for p in files})


def identity():
    return digest(
        [
            source(),
            plan.manifest(),
            common.inputs(),
            mechanism.version(),
            {k: sha(file(HERE / k)) for k in MODULES},
        ]
    )


def check(row, files, text, page):
    for key in ("previous", "guided"):
        mechanism.validate(dict(row, guided=row[key]), files, text, page=page, first=True)
    need(len(row["previous"]["candidates"]) <= 8)
    need(
        row["route"]
        in (
            "DIRECT",
            "SYMBOL",
            "ENTRY",
            "ABSENT",
            "AMBIGUOUS",
            "CONTINUATION",
            "MATCH",
            "REPORT",
            "PREVIOUS",
        )
    )
    exact(row["route"] in ("ABSENT", "AMBIGUOUS"), not row["candidate"]["candidates"])


def observe(child, folder, job, stamp):
    send(job, child.stdin)
    if "change" in job:
        start = installer.line(child, 360)
        check(start["start"], job["files"], job["prior"], False)
        acceptance = mechanism.history_receipt(job, start["receipt"])
        note = common.attested("p24-transition", dict(stamp=digest(stamp), **start))
        save(folder / "transition", note)
        exact(
            common.attest("p24-transition", load(folder / "transition", private=True)),
            note["payload"],
        )
        send(acceptance, child.stdin)
    for name in probes.TYPES if "report" in job else probes.HISTORY:
        save(folder / name, installer.line(child, 420))
        send("NEXT", child.stdin)
    if "change" in job:
        save(folder / "reject", installer.line(child, 360))
        send("NEXT", child.stdin)
    exact(installer.line(child), "SEALED")


def read(folder, job, stamp):
    directory(folder)
    names = set()

    def get(k):
        names.add(k)
        return load(folder / k, private=True)

    exact(get("intent"), stamp)
    result = {}
    if "change" in job:
        note = get("transition")
        value = common.attest("p24-transition", note)
        exact(value["stamp"], digest(stamp))
        mechanism.history_receipt(job, value["receipt"])
        check(value["start"], job["files"], job["prior"], False)
        result.update(start=value["start"], transition=digest(note), reject=get("reject"))
        exact(result["reject"], list(mechanism.REJECT))
    files = job["files"] | job.get("change", {})
    for k, q in zip(
        probes.TYPES if "report" in job else probes.HISTORY, job["texts"], strict=True
    ):
        row = get(k)
        check(row, files, q, "report" in job)
        result[k] = row
    exact(sorted(f.name for f in folder.iterdir() if f.name != "close"), sorted(names))
    return result


def batches(mode):
    if mode == "cases":
        from . import corpus

        yield from corpus.scheduled()
        return
    pins = probes.pinned()
    if mode in ("old", "smoke"):
        for n in [2] if mode == "smoke" else range(1, 9):
            subject = probes.obtain(pins, "long", n)
            yield (n, "long"), dict(report=True, line="report" + str(n), **subject)
    if mode in ("history", "smoke"):
        for n, variant in (
            [(1, "prior")] if mode == "smoke" else mechanism.allocation("adjacent")
        ):
            subject = probes.obtain(pins, "adjacent", n)
            yield (n, variant), mechanism.message("adjacent", n, variant, subject)


def run(mode, image, *, audit=False):
    folder = Path("/" + mode) if audit else common.OUT
    directory(folder)
    need(audit or not Path("/labels").exists())
    code = identity()
    previous = ZERO
    results = []
    for i, (name, job) in enumerate(batches(mode), 1):
        target = folder / f"{i:02}"
        if not target.exists() and not audit:
            exact(sorted(p.name for p in folder.iterdir()), [f"{j:02}" for j in range(1, i)])
            print("START", mode, i, flush=True)
            with lab.session("report" if "report" in job else "history") as (child, seen):
                if mode == "smoke" and image is None:
                    print("IMAGE", seen, flush=True)
                    image = seen
                exact(seen, image, "IMAGE_DRIFT")
                stamp = dict(
                    mode=mode,
                    name=list(name),
                    index=i,
                    code=code,
                    job=digest(job),
                    previous=previous,
                    image=image,
                )
                target.mkdir(mode=0o700)
                sync(folder)
                save(target / "intent", stamp)
                observe(child, target, job, stamp)
            result = read(target, job, stamp)
            save(
                target / "close",
                common.attested("p24-read", dict(intent=stamp, result=digest(result))),
            )
            print("CLOSED", mode, i, flush=True)
        stamp = dict(
            mode=mode,
            name=list(name),
            index=i,
            code=code,
            job=digest(job),
            previous=previous,
            image=image,
        )
        result = read(target, job, stamp)
        note = load(target / "close", private=True)
        exact(common.attest("p24-read", note), dict(intent=stamp, result=digest(result)))
        previous = digest(note)
        results.append([list(name), result])
    exact(
        sorted(p.name for p in folder.iterdir()),
        [f"{j:02}" for j in range(1, len(results) + 1)],
    )
    exact(len(results), dict(smoke=2, old=8, history=16, cases=32)[mode])
    exact(identity(), code)
    print("VERIFIED", mode, len(results), previous, flush=True)
    return dict(mode=mode, image=image, code=code, seal=previous, rows=results)


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    if mode == "smoke":
        run(mode, None)
        return
    from . import lock

    exact(source(), lock.READER)
    exact(identity(), lock.LAB)
    if mode in ("old", "history", "cases"):
        run(mode, lock.IMAGE)
    else:
        from . import grade

        grade.main(mode)


if __name__ == "__main__":
    common.run(main)
