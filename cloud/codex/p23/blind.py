"""Rebuild anonymous deliveries without the assignment table, responder or send capability."""

import sys
import tempfile
from pathlib import Path

from cloud.codex.p21 import packet
from cloud.codex.p21.core import (
    HASH,
    digest,
    directory,
    disconnected,
    exact,
    load,
    need,
    save,
    sha,
)

from . import assessment, common, custody, distribution, orders, render, series

IN = Path("/anonymous")
ARTIFACT = ("project", "step", "prior", "delta")
VERSIONS = ("reference", "fault", "previous")


def check_body(record):
    exact(sorted(record), sorted(ARTIFACT), "MASK")
    p, i = record["project"], record["step"]
    custody.label(p, i)
    exact(record["prior"] is None, i == 1, "ANCESTRY")
    return p, i


def items(note):
    batch = common.attest("inbox", note)
    need(isinstance(batch, dict) and len(batch) in range(8, 129))
    for alias, record in batch.items():
        need(HASH.fullmatch(alias))
        check_body(record)
    return batch


def reconstruct(record, read):
    p, i = check_body(record)
    app = read("participant", p, 1)["initial"].copy()
    if i > 1:
        previous = render.project(read("participant", p, i - 1)["brief"])
        series.restrict(record["prior"], series.step(previous))
        app.update(previous["meta"])
        app.update(record["prior"])
    card = {role: read(role, p, i) for role in ("public", "judge")}
    brief = render.project(read("participant", p, i)["brief"])
    card["brief"] = brief
    exact(series.step(brief), card["judge"]["path"])
    series.restrict(record["delta"], series.step(brief))
    current = dict(app)
    current.update(brief["meta"])
    current.update(record["delta"])
    exact(current[packet.CHECK], orders.CHECK)
    exact(current[packet.SPECIMEN], card["judge"]["test"], "REGRESSION")
    return app, current, card


def outcome(record, read, *, individual):
    prior, current, card = reconstruct(record, read)
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        folder = Path(tmp)
        previous = distribution.build(folder, prior)
        built = distribution.build(folder, current)
        result = assessment.grade(folder, previous, built, card, current[packet.SPECIMEN])
        exact(result["passed"], result["result"] == "reference")
        if individual:
            # Each extra case starts from a new installation and empty data state.
            for name in ("normal", "boundary", "test", "public", "hidden"):
                observed = assessment.single(folder, built, card, name)
                expected = (
                    card["public"]["control"][1]
                    if name == "normal"
                    else card["judge"]["cases"][name][result["result"]]
                )
                exact(observed, expected, "INDIVIDUAL")
    return dict(
        submitted=digest(record),
        history=digest(common.hashes(prior)),
        tree=digest(common.hashes(current)),
        previous=previous[2],
        **result,
    )


def grade(anonymous, see, *, individual):
    deliveries = items(anonymous)
    results = {}
    for i, (code, entry) in enumerate(sorted(deliveries.items()), 1):
        results[code] = see(entry, individual=individual)
        if i % 4 == 0 or i == len(deliveries):
            print("SEALED_ARTIFACTS", i, flush=True)
    return common.attested(
        "verdicts", dict(inbox=digest(anonymous), individual=individual, results=results)
    )


def compare(anonymous, note, *, individual):
    payload = common.attest("verdicts", note)
    answers = payload["results"]
    exact(payload, dict(inbox=digest(anonymous), individual=individual, results=answers))
    records = items(anonymous)
    exact(sorted(answers), sorted(records), "MISSING_GRADE")
    for k, result in answers.items():
        exact(digest(records[k]), result["submitted"], "ALIAS")
        exact(
            sorted(result),
            sorted(
                "submitted history tree previous passed result wheel installation checks count specimen".split()
            ),
        )
        need(result["result"] in VERSIONS)
        exact(result["passed"], result["result"] == "reference")
        exact(result["specimen"], sha(records[k]["delta"][packet.SPECIMEN].encode()))
        need(type(result["count"]) is int and result["count"] >= 14)
        for key in ("history", "tree", "previous", "wheel", "installation", "checks"):
            need(HASH.fullmatch(result[key]))
    return answers


def main():
    disconnected()
    need(
        not any(
            Path("/" + k).exists()
            for k in (
                "hub",
                "witness",
                "book",
                "grades",
                "history",
                "cold",
                "vault/responder",
                "ipc",
                "previous",
                "prefix",
            )
        )
    )
    exact(sorted(f.name for f in common.VAULT.iterdir()), ["judge", "participant", "public"])
    need(not list(common.OUT.iterdir()), "GRADE_EXISTS")
    directory(common.OUT)
    directory(IN)
    exact(sorted(f.name for f in IN.iterdir()), ["packet"])
    records = custody.pinned()

    def decide(body, individual):
        return outcome(body, lambda *a: custody.read(records, *a), individual=individual)

    (arg,) = sys.argv[1:]
    need(arg in ("grade", "regrade"))
    second = arg == "regrade"
    note = load(IN / "packet", private=True)
    save(common.OUT / "intent", dict(commitment=digest(note), independent=second))
    result = grade(note, decide, individual=second)
    compare(note, result, individual=second)
    save(common.OUT / "signed", result)
    print("LOCKED_MARKS", len(result["payload"]["results"]), digest(result), flush=True)


if __name__ == "__main__":
    common.run(main)
