"""A separate installation and regression pass over the actual submitted bytes."""

import csv
import io
import tempfile
from collections import Counter
from pathlib import Path

from cloud.codex.p20.p21 import costs, design

from . import custody, dress, grading, graph, meter, packet, recount, review, warmup
from .core import HERE, digest, exact, file, load, need, put, save, sha

HEADERS = "position step line arm rank route shown lead detail checked messages max_bytes cumulative chain proof".split()


def rebuild(source, deliveries, rows, cells):
    tasks, proofs = custody.audit(Path("/vault"), load(HERE / "seal.json"))
    exact(load(HERE / "practice.json"), warmup.manifest(tasks))
    print("OBJECTS_VERIFIED", graph.verify(source, cells, deliveries), flush=True)
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        last = {}
        for cell, delivered, row in zip(cells, deliveries, rows, strict=True):
            n, k = cell["line"], cell["step"]
            tag = (n, cell["arm"])
            task = tasks[n]
            work = Path(tmp) / str(row["position"])
            work.mkdir(mode=0o700)
            last_build = grading.package(work / "seed", task, 0) if k == 1 else last[tag]
            script = delivered["script"]
            artifacts = (
                script[packet.program(task)].encode(),
                delivered["build"].encode(),
                script[packet.SPECIMEN].encode(),
            )
            built = grading.package(work / "received", task, k, artifact=artifacts)
            faulty = grading.package(work / "mutated", task, k, "fault")
            proof = dict(line=n, step=k)
            for mode, new in (
                ("reference", built),
                ("previous", last_build),
                ("fault", faulty),
            ):
                path = work / mode
                path.mkdir(mode=0o700)
                proof[mode] = grading.pair(path, task, k, mode, last_build, new)
            exact(proof, proofs[n]["rows"][k - 1], "REBUILD")
            last[tag] = built
            row["proof"] = digest(proof)
            print("INSTALLED", row["position"], flush=True)


def table(rows, counts, code, *, dry=False):
    cells = warmup.PLAN if dry else meter.STEPS
    total = len(cells)
    arms = {}
    arrived = 0
    peak = gross = inputs = outputs = 0
    proofs = {}
    chains = set()
    for pos, (row, cell) in enumerate(zip(rows, cells, strict=True), 1):
        exact(sorted(row), sorted(HEADERS))
        exact({k: row[k] for k in cell}, cell)
        exact(row["position"], pos)
        obs = {k: row[k] for k in ("checked", "detail", "lead", "messages", "route", "shown")}
        meter.observation(cell, obs)
        meter.token(row["chain"])
        chains.add(row["chain"])
        meter.token(row["proof"])
        key = cell["line"], cell["step"]
        exact(proofs.setdefault(key, row["proof"]), row["proof"])
        need(type(row["max_bytes"]) is int and 0 < row["max_bytes"] <= 131072)
        for n in range(1, row["messages"] + 1):
            peak = max(peak, costs.PEAK_OBSERVED + gross + costs.RESERVE)
            gross += meter.bill(n)
            inputs += 100 + n
            outputs += 5
            arrived += 1
        exact(row["cumulative"], gross)
    exact([len(chains), len(set(proofs.values())), len(rows)], [total, total // 3, total])
    need(peak <= costs.LIMIT)
    for arm in design.ARMS:
        data = [row for row in rows if row["arm"] == arm]
        arms[arm] = dict(
            positions=len(data),
            continuations=sum(r["step"] > 1 for r in data),
            routes=dict(Counter(r["route"] for r in data)),
            **{
                k: sum(r[k] for r in data)
                for k in ("checked", "detail", "lead", "shown", "messages")
            },
        )
    meter.token(counts["root"])
    meter.token(counts["trial"])
    exact(
        counts,
        dict(
            root=counts["root"],
            trial=counts["trial"],
            events=total * 3 + arrived * 3 + 1,
            arrivals=arrived,
            input=inputs,
            output=outputs,
            peak=peak,
            tariff=gross,
            duplicates=0,
        ),
    )
    matrix = load(HERE / "seal.json")["receipt"]["payload"]["counts"]
    (full,) = [item for item in matrix.values() if item["tickets"] == total // 3]
    return dict(
        program=code,
        build=review.build_spec(),
        ledger=counts,
        arms=arms,
        enrollment=meter.TARIFF,
        verified=total,
        verified_commits=2 * total + len({(c["line"], c["arm"]) for c in cells}),
        builds=3 * full["distinct_builds"],
        paths=3 * full["installation_paths"],
        calls=3 * full["executions"],
        real_model=False,
        authorized=False,
        paid=0,
        rows=sha(encode(rows)),
    )


def encode(rows):
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=HEADERS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def verify():
    content = file(HERE / "deliveries.csv")
    summary = load(HERE / "dress.json")
    rows = []
    for row in csv.DictReader(io.StringIO(content.decode()), strict=True):
        for field in HEADERS:
            if field not in ("arm", "route", "chain", "proof"):
                row[field] = int(row[field])
        rows.append(row)
    need(encode(rows) == content)
    exact(summary, table(rows, summary["ledger"], dress.version()))
    return summary


def practice():
    data = load(HERE / "dry.json")
    exact(sorted(data), ["positions", "summary"])
    summary = data["summary"]
    exact(summary, table(data["positions"], summary["ledger"], dress.version(), dry=True))
    return summary


def main(mode, code):
    root = Path("/deliveries")
    source = dress.Sealed(Path("/vault"))
    deliveries, rows, counts = recount.reconstruct(root, source, meter.STEPS, code)
    rebuild(source, deliveries, rows, meter.STEPS)
    warm = warmup.Samples(Path("/practice"))
    sample, practice_rows, report = recount.reconstruct(Path("/dry"), warm, warmup.PLAN, code)
    rebuild(warm, sample, practice_rows, warmup.PLAN)
    dry = table(practice_rows, report, code, dry=True)
    need(report["trial"] != counts["trial"])
    summary = table(rows, counts, code)
    exact(dress.version(), code)
    if mode == "grade":
        put(Path("/output/deliveries.csv"), encode(rows))
        save(Path("/output/dress.json"), summary)
        save(Path("/output/dry.json"), dict(positions=practice_rows, summary=dry))
    else:
        exact(verify(), summary)
        exact(practice(), dry)
        exact(load(HERE / "dry.json")["positions"], practice_rows)
        need(file(HERE / "deliveries.csv") == encode(rows))
    print("GRADED", digest(summary), flush=True)
