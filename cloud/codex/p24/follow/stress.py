"""Replay all variants and verify both rankings against the installed observations."""

import sys
import tempfile
from pathlib import Path

from cairn.dsh_history import collect
from cairn.dsh_search import focus
from cairn.git import git
from cairn_navigation.resolve import resolve
from cairn_reports.ranking import select_report
from cloud.codex.p21.core import digest, directory, disconnected, exact, load, need, save
from cloud.codex.p23 import common, rankcheck

from .. import challenge, paired, plan
from . import grade, run


def pick(root, docs, query):
    text = focus(query)
    original, before = resolve(root, docs, text, (), None)
    route, leads, support = original, before, False
    if route == "REPORT":
        leads, support = select_report(root, docs, text)
        if not leads:
            route = "ABSENT"
    return dict(route=route, paths=rankcheck.names(leads[:3]), supported=support), (
        original,
        rankcheck.names(before[:3]),
    )


def predict(task, history, language):
    from cloud.codex.p21 import delivery

    queries = challenge.variations(task["texts"], language)
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp)
        git(root, "init", "-q", "-b", "fixture")
        delivery.apply(root, task["files"])
        head = delivery.capture(root, "", 0, "Replay the sealed fixture")
        archive = collect(root, "fresh", head, "app", "tests", 1800)
        docs = [rankcheck.Indexed.model_validate(d.model_dump()) for d in archive.drafts]
        exact(len(set(r.title for r in docs)), len(docs))
        out = {}
        for name, query in queries.items():
            item, (prior, initial) = pick(root, docs, query)
            if name in plan.STYLES:
                baseline = history[name]
                exact(baseline["input"], digest(query))
                exact(
                    [item["route"], prior],
                    [baseline["route"], baseline["prior_route"]],
                    "ROUTE",
                )
                for reader, order in (("initial", initial), ("candidate", item["paths"])):
                    exact(order, [k for k, _ in baseline[reader]["candidates"]], "ORDER")
            out[name] = item
        delivery.tree(root, task["files"])
    return out


def calculate():
    from . import corpus, lock, sealed

    lock.verify()
    index = corpus.pinned()
    record = load(Path("/report/results.json"), private=True)
    public = common.attest("p24-follow-results", record)
    exact(public["corpus"], sealed.CORPUS)
    raw = run.execute("cases", lock.IMAGE, audit=True)
    exact(digest(raw), public["inputs"])
    exact(raw["seal"], public["seal"])
    projected = []
    for sample, entry in zip(corpus.scheduled(), raw["rows"], strict=True):
        key, task = sample
        exact(key, entry[0])
        language = index["-".join(map(str, key))]["language"]
        observed = predict(task, entry[1], language)
        projected.append((key, observed))
        if len(projected) % 4 == 0:
            print("MATCHED", len(projected) * 3, flush=True)
    seal = digest(projected)
    answers = corpus.answers()
    real = grade.observed(raw)
    exact(public["rows"], real)
    rows = [challenge.sanitize(key, results, answers[key]) for key, results in projected]
    exact(seal, digest(projected))
    table = paired.challenges(rows, real)
    lock.verify()
    return dict(
        grader=lock.GRADER,
        source=digest(record),
        commitment=seal,
        issues=paired.principal(real, index),
        rows=rows,
        summary=table,
        risks=paired.risks(table),
    )


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("stress", "auditstress"))
    directory(common.OUT)
    result = calculate()
    dest = common.OUT / "challenge.json"
    if not dest.exists():
        need(mode == "stress" and not list(common.OUT.iterdir()))
        save(dest, common.attested("p24-follow-stress", result))
    record = load(dest, private=True)
    exact(common.attest("p24-follow-stress", record), result)
    exact([v.name for v in common.OUT.iterdir()], ["challenge.json"])
    print("PAIRED", len(result["rows"]), digest(record), flush=True)


if __name__ == "__main__":
    common.run(main)
