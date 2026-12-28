"""Keep P2.1 evidence immutable. Record a new labelled-as-development replay separately."""

import csv
import io
import sys
from collections import Counter
from pathlib import Path

from cloud.codex.p15b.common import send
from cloud.codex.p21 import custody, installer, metrics, packet, review
from cloud.codex.p21.core import (
    HERE as PRIOR,
)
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
    put,
    save,
    sha,
)

from . import lab

HERE = lab.HERE
DATA = Path("/output")


def identity():
    names = [
        HERE / p
        for p in ["lab.py", "lab.sh", "install.py", "observe.py", "replay.py", "protocol.md"]
    ]
    names += sorted((ROOT / "src/cairn_continuity").glob("*.py"))
    return digest([review.version(), {str(p.relative_to(ROOT)): sha(file(p)) for p in names}])


def validate(obs, subject, i):
    exact(sorted(obs), sorted("arm input route messages detail shown guided candidate".split()))
    exact(obs["input"], digest(subject["texts"][i // 2]))
    exact(obs["arm"], review.arm(i))
    need(obs["route"] in review.ROUTES | {"REPORT"})
    allowed = {sha(name.encode()) for name in subject["files"] if name.endswith(".py")}
    for key, limit in [("guided", 8), ("candidate", 3)]:
        entry = obs[key]
        exact(sorted(entry), ["candidates", "size", "view"])
        need(
            type(entry["size"]) is int
            and 0 < entry["size"] <= packet.policy()["max_bytes"][obs["arm"]]
        )
        ids = [key for key, _ in entry["candidates"]]
        need(len(ids) == len(set(ids)) <= limit and set(ids) <= allowed)
        sizes = [v for _, v in entry["candidates"]]
        need(all(type(v) is int and v > 0 for v in sizes) and sum(sizes) < entry["size"])
    detail = int(bool(obs["candidate"]["candidates"]))
    exact(detail, int(obs["route"] not in {"ABSENT", "AMBIGUOUS"}))
    exact(
        [obs["messages"], obs["shown"], obs["detail"]],
        [1 + detail, int(bool(detail) or obs["arm"] == "B"), detail],
    )


def live(subject):
    rows = []
    with lab.session("observe") as (child, build):
        send(subject, child.stdin)
        for i in range(2 * len(subject["texts"])):
            row = installer.line(child)
            validate(row, subject, i)
            rows.append(row)
            send("NEXT", child.stdin)
        exact(installer.line(child), "SEALED")
    return rows, build


def smoke():
    subject = dict(
        files={
            packet.MANIFEST: '[project.scripts]\ninvoice = "invoice:main"\n',
            "app/invoice.py": "def main(): pass\n\ndef invoice_total(): pass\n",
            "app/example.py": "def debug_flag(): return 1\n",
        },
        texts=[
            "Invoice totals are wrong during export.\nFor example debug_flag=True.",
            "请查找 absent_symbol 的定义。\n发票导出时出现了错误。",
            "Find invoice_total.",
        ],
    )
    records, build = live(subject)
    exact([x["route"] for x in records], ["REPORT"] * 2 + ["ABSENT"] * 2 + ["SYMBOL"] * 2)
    need(
        all(
            not x["detail"] or x["candidate"]["candidates"][0][0] == sha(b"app/invoice.py")
            for x in records
        )
    )
    print("SMOKE", len(records), build, flush=True)


def recover(folder, capture):
    directory(folder)
    proofs = custody.public()
    code = identity()
    records = []
    chain = ZERO
    image = None
    files = sorted(p.name for p in folder.iterdir())
    labels = [f"{n}.json" for n in packet.LINES] + ["complete.json"]
    exact(files, labels[: len(files)])
    for n in packet.LINES:
        tag = f"{n}.json"
        subject = custody.extract(proofs, Path("/subjects"), "reader", tag)
        meta = dict(previous=chain, n=n, source=code, question=proofs["reader/" + tag])
        path = folder / tag
        if capture and not path.exists():
            print("BEGIN", n, flush=True)
            rows, build = live(subject)
            exact(identity(), code)
            save(path, dict(meta, rows=rows, build=build))
        item = load(path, private=True)
        if image is None:
            image = item["build"]
        exact(item, dict(meta, rows=item["rows"], build=image))
        need(len(item["rows"]) == 30)
        for i, obs in enumerate(item["rows"]):
            validate(obs, subject, i)
        records.append(item["rows"])
        chain = digest(item)
        print("CHECKED", n, chain[:12], flush=True)
    marker = dict(code=code, chain=chain, installation=image)
    if capture and not (folder / "complete.json").exists():
        save(folder / "complete.json", marker)
    exact(load(folder / "complete.json", private=True), marker)
    return marker, records


def score(records):
    # Old grader consumes "handoff" for its second ranking. The published column
    # explicitly distinguishes the new reader from the unchanged historical score.
    adapted = []
    for group in records:
        rows = []
        for record in group:
            entry = record.copy()
            entry["handoff"] = entry.pop("candidate")
            rows.append(entry)
        adapted.append(rows)
    graded = metrics.grade(adapted, Path("/keys"))
    baseline = list(csv.DictReader(io.StringIO(file(PRIOR / "retrieval.csv").decode())))
    for row, old in zip(graded, baseline, strict=True):
        for key in ("line", "lang", "kind", "arm", "guided", "gcount", "gbytes"):
            exact(str(row[key]), old[key], "BASELINE")
    return metrics.encode(graded).replace(b"handoff,", b"candidate,", 1)


def report(data):
    raw = list(csv.DictReader(io.StringIO(data.decode())))
    baseline = list(csv.DictReader(io.StringIO(file(PRIOR / "retrieval.csv").decode())))
    results = {}
    for row, old in zip(raw, baseline, strict=True):
        exact(list(row), ["candidate" if k == "handoff" else k for k in metrics.FIELDS])
        for key in ("line", "lang", "kind", "arm", "guided", "gcount", "gbytes"):
            exact(row[key], old[key])
        for k in ("messages", "size", "shown", "detail", "count", "candidate"):
            row[k] = int(row[k])
        need(row["route"] in review.ROUTES | {"REPORT"})
        need(
            0 <= row["candidate"] <= row["count"] <= 3
            and 0 < row["size"] <= packet.policy()["max_bytes"][row["arm"]]
        )
        exact(row["detail"], int(row["count"] > 0))
        exact(row["messages"], 1 + row["detail"])
        exact(row["shown"], int(bool(row["detail"]) or row["arm"] == "B"))
        exact(row["detail"], int(row["route"] not in {"ABSENT", "AMBIGUOUS"}))
        if row["kind"] not in metrics.POSITIVE:
            exact(row["candidate"], 0)
    need(len(raw) == 180)
    for arm in "GB":
        items = [r for r in raw if r["arm"] == arm]
        results[arm] = {
            key: metrics.statistics(
                [dict(r, handoff=r["candidate"]) for r in items if r["kind"] == key], "handoff"
            )
            for key in packet.KINDS
        }
    passed = all(
        results[a][k]["first"] >= 15
        if k in metrics.POSITIVE
        else results[a][k]["false_positive"] == 0
        for a in "GB"
        for k in packet.KINDS
    )
    return dict(
        groups=results,
        checklist=passed,
        routes=dict(Counter(r["route"] for r in raw)),
        observations=len(raw),
        messages=sum(r["messages"] for r in raw),
        details=sum(r["detail"] for r in raw),
    )


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    custody.baseline()
    if mode == "smoke":
        smoke()
    elif mode == "collect":
        recover(DATA, True)
    else:
        need(mode in {"score", "audit"})
        evidence, records = recover(Path("/audit"), False)
        blob = score(records)
        result = dict(evidence=evidence, table=sha(blob), results=report(blob))
        if mode == "score":
            put(DATA / "reports.csv", blob)
            save(DATA / "reports.json", result)
        else:
            exact(load(HERE / "reports.json"), result)
            need(file(HERE / "reports.csv") == blob)
        print("SCORED", result["results"]["checklist"], digest(result), flush=True)
    print("CLEAN", flush=True)


if __name__ == "__main__":
    lab.isolated(main)
