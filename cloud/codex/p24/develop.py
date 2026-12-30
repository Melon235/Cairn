"""Development projections only. Recheck earlier observations before diagnosing ranks."""

import tempfile
from pathlib import Path

from cairn.dsh_history import collect
from cairn.dsh_search import focus
from cairn.first_contact.select import _related
from cairn.git import git
from cairn.guided.rank import rank
from cairn.guided.words import hints
from cairn_continuity.reports import subject_lines
from cairn_navigation.repro import corroborate
from cairn_navigation.resolve import resolve
from cloud.codex.p21.core import digest, disconnected, exact, need, raw, sha
from cloud.codex.p23 import common, mechanism, probes, rankcheck


def check(tree, docs, text):
    prose = "\n".join(subject_lines(text))
    head = prose.partition("\n")[0]
    ranking = {}
    for k, query in (("head", head), ("body", prose), ("full", text)):
        ranking[k] = rankcheck.names(rank(tree, docs, query, hints(query)))
        ranking[k + "2"] = rankcheck.names(
            rank(tree, docs, query, _related(query, hints(query)), separate_definitions=True)
        )
    _, picked = resolve(tree, docs, text, (), None)
    ranking["final"] = rankcheck.names(picked[:3])
    example = corroborate(tree, docs, text, prose)
    ranking["hit"] = rankcheck.names([example[0]]) if example else []
    ranking["ok"] = ranking["hit"] if example and example[1] else []
    return ranking


def main():
    disconnected()
    from cloud.codex.p21 import delivery

    need(not common.OUT.exists())
    source = mechanism.run("long", audit=True)
    rows = {(v["n"], v["variant"]): v["data"]["row"] for v in source["rows"]}
    records = probes.pinned()
    projected, old = [], []
    for n in range(1, 9):
        item = probes.obtain(records, "long", n)
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            tree = Path(tmp)
            git(tree, "init", "-q", "-b", "fixture")
            delivery.apply(tree, item["files"])
            head = delivery.capture(tree, "", 0, "Read-only source check")
            history = collect(tree, "fresh", head, "app", "tests", 1800)
            docs = [rankcheck.Indexed.model_validate(d.model_dump()) for d in history.drafts]
            need(len({d.title for d in docs}) == len(docs))
            for style, text in zip(probes.TYPES, item["texts"], strict=True):
                seen = rows[n, style]
                exact(seen["input"], digest(text))
                before = rankcheck.replay(tree, docs, text, seen)
                old.append(before)
                ranking = check(tree, docs, focus(text))
                projected.append(
                    (
                        n,
                        style,
                        dict(previous=before["observed"], guided=before["guided"], **ranking),
                    )
                )
            delivery.tree(tree, item["files"])
    exact(digest(old), rankcheck.PROJECTION)
    frozen = digest(projected)
    for n, style, ranking in projected:
        label = probes.obtain(records, "long", n, label=True)
        target = sha(label["target"].encode())
        out = {k: v.index(target) + 1 if target in v else 0 for k, v in ranking.items()}
        print(raw(dict(n=n, style=style, **out)).decode())
    exact(digest(projected), frozen)
    print(raw(dict(frozen=frozen)).decode())


if __name__ == "__main__":
    common.run(main)
