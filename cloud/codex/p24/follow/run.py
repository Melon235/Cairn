"""Record the revised installed display, and the three controls, before joining labels."""

import sys
from pathlib import Path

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

from .. import lock as original
from .. import measure
from . import design, lab

HERE = Path(__file__).resolve().parent
SOURCES = ("__init__.py", "bridge.py", "topics.py", "ranking.py", "example.py")
RUNTIME = ("design.py", "develop.py", "develop.sh", "run.py", "run.sh", "lab.py", "observe.py")
ASSESS = ("grade.py", "stress.py")


def contents(where, names):
    return {n: sha(file(where / n)) for n in names}


def source():
    root = ROOT / "src/cairn_reports"
    exact(sorted(str(p.relative_to(root)) for p in root.rglob("*.py")), sorted(SOURCES))
    return digest(contents(root, SOURCES))


def identity():
    exact(measure.identity(), original.LAB)
    return digest(
        [
            original.LAB,
            source(),
            design.intent(),
            contents(HERE, RUNTIME),
            contents(HERE.parent, ("grade.py", "challenge.py", "paired.py")),
        ]
    )


def assessment():
    return digest([identity(), contents(HERE, ASSESS)])


def batches(mode):
    if mode == "cases":
        from . import corpus

        yield from corpus.scheduled()
    else:
        need(mode in ("smoke", "history"))
        yield from measure.batches(mode)


def check(row, files, text, page):
    # Reuse the original checks, including the real client open/edit boundaries.
    mechanism.validate(dict(row, guided=row["initial"]), files, text, page=page, first=True)
    need(len(row["initial"]["candidates"]) <= 3)
    if row["prior_route"] != "REPORT":
        exact(row["route"], row["prior_route"])
        exact(row["initial"], row["candidate"])
    else:
        need(row["initial"]["candidates"])
        need(row["route"] in ("REPORT", "ABSENT"))


def read(target, job, stamp):
    result = measure.read(target, job, stamp)
    if "change" in job:
        check(result["start"], job["files"], job["prior"], False)
    files = job["files"] | job.get("change", {})
    for k, q in zip(
        probes.TYPES if "report" in job else probes.HISTORY, job["texts"], strict=True
    ):
        check(result[k], files, q, "report" in job)
    return result


def execute(mode, image, *, audit=False):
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
            with lab.fixture.session("report" if "report" in job else "history") as (
                child,
                seen,
            ):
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
                measure.observe(child, target, job, stamp)
            result = read(target, job, stamp)
            save(
                target / "close",
                common.attested("p24-follow-read", dict(intent=stamp, result=digest(result))),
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
        exact(common.attest("p24-follow-read", note), dict(intent=stamp, result=digest(result)))
        previous = digest(note)
        results.append([list(name), result])
    exact(
        sorted(p.name for p in folder.iterdir()),
        [f"{j:02}" for j in range(1, len(results) + 1)],
    )
    exact(len(results), dict(smoke=2, history=16, cases=32)[mode])
    exact(identity(), code)
    print("VERIFIED", mode, len(results), previous, flush=True)
    return dict(mode=mode, image=image, code=code, seal=previous, rows=results)


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    if mode == "reconcile":
        installed = load(Path("/smoke/01/intent"), private=True)["image"]
        execute("smoke", installed, audit=True)
        return
    if mode == "smoke":
        lab.configure()
        need(not list(common.OUT.iterdir()))
        execute("smoke", None)
        return
    from . import lock

    lock.verify()
    if mode in ("history", "cases"):
        lab.configure()
        execute(mode, lock.IMAGE)
    else:
        from . import grade

        grade.main(mode)


if __name__ == "__main__":
    common.run(main)
