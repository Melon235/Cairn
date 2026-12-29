"""Disjoint, non-slot checks for a wide ticket and a lineage with a failed turn."""

from pathlib import Path

from cloud.codex.p21 import packet
from cloud.codex.p21.core import decode, digest, disconnected, exact, need, raw, save

from . import common, custody, demo, orders, ordinary, pipeline, render, series


def stand_in(i):
    seed, brief, reply, example = demo.example()
    ticket = decode(brief["meta"][orders.NOTES].encode())
    prefix = "Correct the prior instructions. " if i == 3 else ""
    ticket["contract"] = prefix + brief["request"] + f" Preserve intake desk revision {i}."
    # Exercise a whole line as long as the largest locked work order.
    ticket["padding"] = ""
    ticket["padding"] = "a" * (2046 - len(raw(ticket)))
    brief["request"] = ticket["contract"]
    brief["meta"][orders.NOTES] = raw(ticket).decode() + "\n"
    brief["meta"][packet.MANIFEST] = brief["meta"][packet.MANIFEST].replace("1.1.0", f"1.{i}.0")
    exact(len(brief["meta"][orders.NOTES].encode()), 2047)
    reply["first"] += f"\n# Candidate revision {i}\n"
    reply["revision"] += f"\n# Current revision {i}\n"
    return seed, render.project(brief), reply, example


def probe(batch, arm, p, steps, code):
    work = common.OUT / batch
    work.mkdir(mode=0o700)
    history = []
    previous = None
    for i in range(1, steps + 1):
        seed, brief, reply, example = stand_in(i)
        cell = dict(project=p, batch=batch, step=i, arm=arm, number=i, scope="M")
        job = dict(
            identity=digest([code, cell]),
            seed=seed,
            brief=brief,
            history=history,
            cell=cell,
            text=custody.messages(brief),
        )
        print("TESTING", batch, i, flush=True)
        row = pipeline.do_one(work, job, reply, example, code, demo.IMAGE, previous)
        tests = ordinary.verify(job, row, example["command"])
        exact([t["passed"] for t in tests["tests"]], [False, True] if arm == "B" else [False])
        save(common.OUT / f"test-{i}", tests)
        exact(bool(row["prior"]), series.prelude(cell) or i > 1)
        previous = row
        history.append(
            dict(
                cell=cell,
                brief=brief,
                delta=row["drafts"][-1]["delta"],
                passed=arm == "B" and i != 2,
                base=row["result"]["base"],
                commit=row["result"]["commit"],
                start=row["claim"]["run"]["snapshot"],
                end=row["result"]["end"],
                grade=digest(["control", i]),
                closed=digest(row),
            )
        )
        print("TESTED", batch, i, len(row["events"]), flush=True)


def run():
    disconnected()
    need(not Path("/vault").exists() and not list(common.OUT.iterdir()))
    code = digest(
        [
            demo.identity(),
            common.fingerprint(["tryout.py", "ordinary.py", "render.py", "tryout.sh"]),
        ]
    )
    if Path("/historic").exists():
        probe("practice", "B", 6, 1, code)
    else:
        probe("study", "B", 1, 4, code)
    save(common.OUT / "confirmed", dict(code=code))


if __name__ == "__main__":
    common.run(run)
