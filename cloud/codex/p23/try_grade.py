"""Read-only full grade/regrade qualification on the public desk exercise only."""

from pathlib import Path

from cloud.codex.p21.core import decode, digest, disconnected, exact, load, need

from . import (
    blind,
    common,
    custody,
    demo,
    matrix,
    orders,
    ordinary,
    pipeline,
    release,
    series,
    tryout,
)


def controls(role, p, i):
    exact(p, 1)
    seed, brief, script, public = tryout.stand_in(i)
    if role == "participant":
        brief["meta"][orders.NOTES] = brief["meta"][orders.NOTES].replace("\n", "") + "\n"
        return dict(initial=seed if i == 1 else None, brief=brief)
    if role == "public":
        return public
    exact(role, "judge")
    cases = {}
    sample = decode(script["test"].encode())["request"]
    for k, req in dict(
        public=public["example"][0],
        test=sample,
        hidden=dict(id="hidden", data=[6, 4], op="tags"),
        boundary=dict(id="edge", data=[4, 4], op="tags"),
    ).items():
        good = sum(x >= 4 for x in req["data"])
        old = sum(x > 4 for x in req["data"])
        cases[k] = dict(
            request=req,
            reference=[0, good, True],
            previous=[0, old, True],
            fault=[0, good - int(k == "boundary"), True],
        )
    return dict(cases=cases, test=script["test"], regression=[], path=series.step(brief))


def work():
    folder = Path("/exercise")
    code = digest(
        [
            demo.identity(),
            common.fingerprint(["tryout.py", "ordinary.py", "render.py", "tryout.sh"]),
        ]
    )
    exact(load(folder / "confirmed", private=True), dict(code=code))
    history = []
    group = []
    previous = None
    for i in range(1, 5):
        p = folder / "study" / f"{i:02}"
        seed, brief, reply, example = tryout.stand_in(i)
        cell = dict(project=1, batch="study", step=i, arm="B", number=i, scope="M")
        job = dict(
            identity=digest([code, cell]),
            seed=seed,
            brief=brief,
            history=list(history),
            cell=cell,
            text=custody.messages(brief),
        )
        row = pipeline.check_one(
            p, job, reply, example, code, demo.IMAGE, previous, recheck=True
        )
        tests = ordinary.verify(job, row, example["command"])
        exact(tests, load(folder / f"test-{i}", private=True))
        item = dict(
            job=job,
            row=row,
            local=tests,
            stamp=digest(load(p / "closed", private=True)),
            ordinary=digest(tests),
        )
        group.append(item)
        line = release.snapshot(item, [dict(passed=i != 2)])
        line.update(grade=digest(["control", i]), closed=digest(row))
        history.append(line)
        previous = row
    exact(group[2]["row"]["prior"]["payload"]["value"]["result"], "FAILED")
    return group


def main():
    disconnected()
    need(not any(Path("/" + k).exists() for k in ("vault", "book", "hub", "ipc", "out")))
    items = work()

    def build(body, *, individual):
        return blind.outcome(body, controls, individual=individual)

    results = []
    codes = set()
    for again in (False, True):
        private, packet = release.mask(items)
        need(codes.isdisjoint(packet["payload"]))
        codes.update(packet["payload"])
        grades = blind.grade(packet, build, individual=again)
        results.append(release.unlock(items, private, packet, grades, second=again))
    exact(*results)
    for row, marks in zip(items, results[0], strict=True):
        experience = matrix.observation(row, marks)
        exact(experience["decisions"], ["previous", "reference"])
        exact(experience["regular"], [False, True])
        exact(experience["installed"], [False, True])
    print("REPEATABLE", len(codes), digest(results[0]), flush=True)


if __name__ == "__main__":
    common.run(main)
