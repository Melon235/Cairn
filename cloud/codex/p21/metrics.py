"""Grade the frozen observation chain, never a partially completed subject."""

import csv
import io
from collections import Counter
from pathlib import Path

from . import custody, packet, review
from .core import HASH, HERE, digest, exact, file, load, need, put, save, sha

FIELDS = "line lang kind arm guided gcount handoff count route shown detail messages gbytes size".split()
POSITIVE = packet.KINDS[:3]


def ordering(record, key):
    return [item[0] for item in record[key]["candidates"]]


def rank(order, target):
    return order.index(target) + 1 if target is not None and target in order else 0


def grade(collected, folder):
    proofs = custody.public()
    all_rows = []
    for line, observations in zip(packet.LINES, collected, strict=True):
        data = custody.extract(proofs, folder, "tasks", f"{line}.json")
        packet.shape(data)
        exact(line, data["line"])
        ordered = custody.questions(data)
        for i, rec in enumerate(observations):
            q = ordered[i // 2]
            exact(digest(q["text"]), rec["input"])
            target = sha(packet.program(data).encode()) if q["kind"] in POSITIVE else None
            new = ordering(rec, "handoff")
            old = ordering(rec, "guided")
            row = [
                line,
                q["lang"],
                q["kind"],
                rec["arm"],
                rank(old, target),
                len(old),
                rank(new, target),
                len(new),
                rec["route"],
                rec["shown"],
                rec["detail"],
                rec["messages"],
                rec["guided"]["size"],
                rec["handoff"]["size"],
            ]
            all_rows.append(dict(zip(FIELDS, row, strict=True)))
    return all_rows


def statistics(data, method):
    count = "count" if method == "handoff" else "gcount"
    positive = [r for r in data if r["kind"] in POSITIVE]
    negative = [r for r in data if r["kind"] not in POSITIVE]
    return dict(
        answers=len(positive),
        first=sum(r[method] == 1 for r in positive),
        top5=sum(1 <= r[method] <= 5 for r in positive),
        wrong_only=sum(bool(r[count]) and not r[method] for r in positive),
        omitted=sum(r[count] == 0 for r in positive),
        negatives=len(negative),
        false_positive=sum(r[count] > 0 for r in negative),
    )


def table(rows):
    need(len(rows) == 180)
    expected = {
        (n, lang, kind, arm)
        for n in packet.LINES
        for lang, kind in packet.PROBES
        for arm in "GB"
    }
    need({(r["line"], r["lang"], r["kind"], r["arm"]) for r in rows} == expected)
    results = {}
    for i, r in enumerate(rows):
        exact(sorted(r), sorted(FIELDS))
        need(
            all(type(r[k]) is int for k in FIELDS if k not in {"lang", "arm", "route", "kind"})
        )
        need(r["line"] == i // 30 + 1 and r["arm"] == review.arm(i % 30))
        if i % 2:
            first = rows[i - 1]
            need((first["lang"], first["kind"]) == (r["lang"], r["kind"]))
        need(0 <= r["guided"] <= r["gcount"] <= 8 and 0 <= r["handoff"] <= r["count"] <= 3)
        need(r["route"] in review.ROUTES)
        if r["kind"] not in POSITIVE:
            need(not r["guided"] and not r["handoff"])
        exact(r["detail"], int(r["count"] > 0))
        need(bool(r["count"]) == (r["route"] not in {"ABSENT", "AMBIGUOUS"}))
        exact(r["shown"], int(r["arm"] == "B" or r["detail"]))
        exact(r["messages"], 1 + r["detail"])
        need(
            0 < min(r["gbytes"], r["size"])
            and max(r["gbytes"], r["size"]) <= packet.policy()["max_bytes"][r["arm"]]
        )
    for arm in "GB":
        data = [r for r in rows if r["arm"] == arm]
        groups = {}
        for method in ("guided", "handoff"):
            groups[method] = dict(
                total=statistics(data, method),
                by_kind={
                    k: statistics([r for r in data if r["kind"] == k], method)
                    for k in packet.KINDS
                },
                by_language={
                    k: statistics([r for r in data if r["lang"] == k], method)
                    for k in packet.LANGUAGES
                },
            )
        results[arm] = groups
    passed = all(
        not results[a]["handoff"]["total"]["false_positive"]
        and all(results[a]["handoff"]["by_kind"][k]["first"] >= 15 for k in ("first", "exact"))
        for a in "GB"
    )
    return dict(
        groups=results,
        projections=180,
        messages=sum(r["messages"] for r in rows),
        detail=sum(r["detail"] for r in rows),
        routes=dict(Counter(r["route"] for r in rows)),
        local_threshold=passed,
        third_party_approval=False,
        authorized=False,
    )


def encode(rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def compare(records, marker, mode):
    rows = grade(records, Path("/tasks"))
    result = table(rows)
    blob = encode(rows)
    summary = dict(
        observations=sha(blob), evidence=marker, results=result, scorer=review.version()
    )
    if mode == "score":
        put(Path("/output/retrieval.csv"), blob)
        save(Path("/output/retrieval.json"), summary)
    else:
        exact(verify(), summary)
        need(file(HERE / "retrieval.csv") == blob)
    print(
        "SCORED",
        result["projections"],
        result["messages"],
        result["detail"],
        result["local_threshold"],
        digest(summary),
        flush=True,
    )


def verify():
    rows = []
    body = file(HERE / "retrieval.csv")
    data = load(HERE / "retrieval.json")
    for row in csv.DictReader(io.StringIO(body.decode()), strict=True):
        for k in FIELDS:
            if k not in {"lang", "arm", "kind", "route"}:
                row[k] = int(row[k])
        rows.append(row)
    need(body == encode(rows))
    marker = data["evidence"]
    exact(sorted(marker), ["build", "chain", "code", "observations", "subjects"])
    exact(
        [marker["code"], marker["observations"], marker["subjects"]],
        [review.recorded_version(marker), 180, 6],
    )
    need(HASH.fullmatch(marker["chain"]))
    build = marker["build"]
    exact(build, review.build_spec())
    old = load(HERE.parent / "p20/rehearsal.json")["memory"]
    exact([build["product"], build["wheel"]], [old["environment"], old["wheel"]])
    need(
        HASH.fullmatch(build["tests"])
        and type(build["files"]) is int
        and build["files"] > old["installed_entries"]
    )
    exact(
        data,
        dict(
            evidence=marker,
            observations=sha(body),
            results=table(rows),
            scorer=review.version(),
        ),
    )
    return data
