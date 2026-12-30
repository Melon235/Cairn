"""Verify the new confirmation separately. The failed first result remains public."""

from cloud.codex.p21.core import digest, exact, load, need
from cloud.codex.p23 import common

from .. import evidence, insights, paired, plan
from .. import grade as reference
from . import corpus, design, grade, lock, run


def record(name, expected, purpose=None):
    row = load(run.HERE / (name + ".json"))
    exact(digest(row), expected, "UNPINNED")
    return common.attest("p24-follow-" + (purpose or name), row)


def pins():
    from . import sealed

    index = corpus.pinned()
    data = record("corpus", sealed.CORPUS)
    evidence.validate_inputs(data, index, load(run.HERE / "releases.json"), corpus.PACKAGES, 5)
    need(not set(dict(corpus.PACKAGES)) & set(dict(plan.PACKAGES)))
    # Different subjects, questions and ground truth must be committed before measurement.
    old = evidence.inputs()
    for field in ("subjects", "labels"):
        need(not {v[field] for v in old.values()} & {v[field] for v in index.values()})
    need(
        {p[0] for r in old.values() for p in r["texts"]}.isdisjoint(
            p[0] for r in index.values() for p in r["texts"]
        )
    )
    return index


def configuration(data):
    lock.verify()
    exact(
        [data[k] for k in ("lab", "reader", "grader", "image")],
        [lock.LAB, lock.READER, lock.GRADER, lock.IMAGE],
    )
    evidence.hashes([data["inputs"], data["seal"], lock.SMOKE, lock.DEVELOPMENT])


def handoff(data):
    configuration(data)
    return evidence.transitions(data["transitions"])


def visible(row):
    evidence.view(row)
    base = row["initial"]
    seen = bool(base["files"])
    route = row["prior_route"]
    # Check the original candidate against its own route and cap. It has no
    # installed open or message of its own in this observation.
    evidence.view(
        dict(row, candidate=base, route=route, opened=int(seen), messages=1 + 2 * int(seen))
    )
    if route != "REPORT":
        exact(row["route"], route)
        exact(row["candidate"], base)
    else:
        need(row["route"] in ("REPORT", "ABSENT"))


def scoring(data, index):
    from . import sealed

    configuration(data)
    exact(data["corpus"], sealed.CORPUS)
    rows = data["rows"]
    for row in rows:
        visible(row)
    issues = paired.principal(rows, index)
    table = reference.describe(rows)
    exact(data["scopes"], table)
    changes = grade.comparison(rows)
    exact(data["changes"], changes)
    exact(data["screen"], all(v["total"]["screen"] for v in table.values()))
    return table, issues, changes


def failures(row):
    missed = all(row[k]["rank"] == 0 for k in plan.STYLES)
    displaced = row["plain"]["rank"] == 1 and row["mislabeled"]["decoy"]
    return "OMITTED" if missed else "DISPLACED" if displaced else None


def review(links, results, stress):
    index = pins()
    history = handoff(record("links", links))
    data = record("results", results)
    table, issues, changes = scoring(data, index)
    extra = record("challenge", stress, "stress")
    exact([extra["grader"], extra["source"]], [lock.GRADER, results])
    evidence.hashes([extra["commitment"], links, results, stress, data["seal"]])
    checks = paired.challenges(extra["rows"], data["rows"])
    risks = paired.risks(checks)
    exact([extra["issues"], extra["summary"], extra["risks"]], [issues, checks, risks])
    gates = design.criteria(table, risks, history["screen"])
    exact(gates["ranking"], data["screen"])
    return dict(
        reader=lock.READER,
        corpus=data["corpus"],
        conditions=len(data["rows"]),
        extra=len(extra["rows"]) * len(paired.EXTRA),
        history=history,
        opened=sum(r["opened"] for r in data["rows"]),
        messages=sum(r["messages"] for r in data["rows"]),
        totals={s: g["total"] for s, g in table.items()},
        issues={s: g["together"] for s, g in issues.items()},
        detail=insights.ranking(data["rows"], index, initial_control=True),
        widening=insights.widening(data["rows"], initial_control=True),
        changes=changes,
        examples=insights.example_pairs(extra["rows"], checks),
        diagnostic_cases=[
            dict(project=int(r["project"]), case=r["case"], scope=r["scope"], kind=kind)
            for r in extra["rows"]
            if (kind := failures(r))
        ],
        stress=risks,
        checks=gates,
        edited_outcomes_measured=False,
        independently_authored=False,
    )
