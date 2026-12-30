"""Development-only projections on the failed cohort. No new case can be read here."""

import sys
import tempfile
from pathlib import Path

from cairn.dsh_history import collect
from cairn.dsh_search import focus
from cairn.git import git
from cairn_navigation.resolve import resolve
from cairn_reports.example import reference
from cairn_reports.ranking import narrative, place, report, text_leads
from cairn_reports.topics import topics
from cloud.codex.p21.core import digest, disconnected, exact, load, need, raw, sha
from cloud.codex.p23 import common, rankcheck

from .. import challenge, corpus, paired, plan
from . import design


def evaluate(root, docs, text, seen, full):
    query = focus(text)
    subject = narrative(query)
    route = seen["route"]
    if full:
        actual, base = resolve(root, docs, query, (), None)
        exact(actual, route)
        exact(len(base[:3]), seen["files"])
    if route != "REPORT":
        exact(seen["files"], 0)
        return dict(paths=[], support=[0, 0, 0], base=[])
    title = topics(subject.partition("\n")[0])
    body = text_leads(root, docs, subject)
    hint = reference(root, docs, query, topics(subject))
    support = (
        [len(hint.declared), len(hint.internal), len(hint.internal & title)] if hint else None
    )
    paths = rankcheck.names(place(body, hint, title)[:3])
    if full:
        exact(paths, rankcheck.names(report(root, docs, query)[:3]))
    return dict(
        paths=paths,
        support=support,
        base=rankcheck.names(body[:3]),
    )


def inspect(job, lang, data, full):
    from cloud.codex.p21 import delivery

    queries = challenge.variations(job["texts"], lang)
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp)
        git(root, "init", "-q", "-b", "fixture")
        delivery.apply(root, job["files"])
        head = delivery.capture(root, "", 0, "Develop the revised reader")
        archive = collect(root, "fresh", head, "app", "tests", 1800)
        docs = [rankcheck.Indexed.model_validate(d.model_dump()) for d in archive.drafts]
        need(len(set(r.title for r in docs)) == len(docs))
        out = {
            k: evaluate(root, docs, q, data[k], full)
            for k, q in queries.items()
            if full or k in ("plain", "example", "noise", "mislabeled")
        }
        delivery.tree(root, job["files"])
        return out


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("explore", "verify"))
    full = mode == "verify"
    held = load(corpus.HERE / "challenge.json")
    exact(digest(held), design.AUX)
    public = common.attest("p24-challenge", held)
    exact(public["source"], design.MAIN)
    schedule = corpus.pinned()
    projected = []
    for (key, job), row in zip(corpus.scheduled(), public["rows"], strict=True):
        p, i, s = key
        exact([row["project"], row["case"], row["scope"]], [str(p), i, s])
        lang = schedule[f"{p}-{i}-{s}"]["language"]
        projected.append((key, inspect(job, lang, row, full)))
        if len(projected) % 8 == 0:
            print("CHECKED", len(projected), flush=True)
    labels = corpus.answers()
    results = []
    for key, items in projected:
        target = sha(labels[key]["target"].encode())
        decoy = sha(labels[key]["distractor"].encode())
        p, i, s = key
        record = dict(p=p, i=i, scope=s)
        for k, obj in items.items():
            ids = obj["paths"]
            base = obj["base"]
            record[k] = [
                ids.index(target) + 1 if target in ids else 0,
                int(ids[:1] == [decoy]),
                base.index(target) + 1 if target in base else 0,
                obj["support"],
            ]
        results.append(record)
        if not full:
            print(raw(record).decode())
    for s in plan.SCOPES:
        rows = [r for r in results if r["scope"] == s]
        for k in paired.VARIANTS if full else ("plain", "example", "noise", "mislabeled"):
            print(
                s,
                k,
                *(sum(r[k][0] == i for r in rows) for i in range(4)),
                sum(r[k][1] for r in rows),
                sum(r["plain"][0] == 1 and r[k][1] for r in rows),
            )
    print("REPLAY", mode, digest(results), flush=True)


if __name__ == "__main__":
    common.run(main)
