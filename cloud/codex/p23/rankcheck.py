"""Post-observation reconstruction of ranking stages, without serving a client.

This only diagnoses file inclusion. Require exact membership in both displayed
sets. Check the two orders separately and never substitute reconstructed ranks
for observed ones. Join file labels only after both projections are frozen.
"""

import tempfile
from collections import Counter
from pathlib import Path

from cairn.dsh_history import collect
from cairn.dsh_search import focus
from cairn.first_contact.select import _related, select
from cairn.git import git
from cairn.guided.rank import rank
from cairn.guided.words import hints
from cairn.models import Draft
from cairn_continuity.reports import (
    _eligible,
    change_subject,
    choices,
    intent,
)
from cloud.codex.p21.core import digest, disconnected, exact, load, need, raw, sha

from . import anchor, common, mechanism, probes

# Pins secondary mechanics only. Never changes the preregistered experiment.
PROJECTION = "32068a57181d306629f3be22afdcc070baf505ce190e155a1605974e38393c24"


class Indexed(Draft):
    # The ranker only needs the collector's unmodified facts and a stable
    # per-file identifier for merging. This is never an authorized record.
    @property
    def memory_id(self):
        return sha(self.title.encode())


def names(leads):
    values = [r.record.memory_id for r in leads]
    exact(len(set(values)), len(values))
    return values


def replay(root, records, task, sample):
    text = focus(task)
    need(change_subject(text) is None)
    job = intent(text)
    aliases = hints(text)
    full = rank(root, records, text, aliases)
    ref = _eligible(full)
    guided = [k for k, _ in sample["guided"]["candidates"]]
    exact(sorted(names(ref[:3])), sorted(guided), "GUIDED_SET")
    exact(names(ref[:1]), guided[:1], "GUIDED_LEAD")
    if job.report:
        route, chosen = choices(root, records, job, ())
        base = rank(root, records, job.subject, hints(job.subject))
        eligible = _eligible(base)
    else:
        need(not job.excluded and not job.names)
        route, chosen = select(root, records, text, aliases, frozenset(), ())
        base = rank(root, records, text, _related(text, aliases), separate_definitions=True)
        eligible = chosen
    exact(route, sample["route"])
    need(route in ("REPORT", "MATCH"))
    visible = [k for k, _ in sample["candidate"]["candidates"]]
    exact(names(chosen[:3]), visible, "CANDIDATE_ORDER")
    return dict(
        route=route,
        observed=visible,
        guided=guided,
        baseline=names(ref[:3]),
        ranked=names(base),
        eligible=names(eligible),
        combined=names(chosen),
    )


def reason(obs, target):
    if target in obs["combined"][:3]:
        return "visible"
    if target in obs["combined"]:
        return "below_three"
    if target in obs["eligible"]:
        return "removed_by_merge"
    if target in obs["ranked"]:
        return "below_threshold"
    return "not_ranked"


def main():
    disconnected()
    # The fixture's integration adapter is mounted in the offline sandbox only.
    from cloud.codex.p21 import delivery

    need(not common.OUT.exists())
    note = load(common.HERE / "mechanism.json")
    exact(digest(note), anchor.MECHANISM)
    source = mechanism.run("long", audit=True)
    exact([source["seal"], source["version"]], [note["roots"]["long"], note["code"]])
    rows = {(v["n"], v["variant"]): v["data"]["row"] for v in source["rows"]}
    records = probes.pinned()
    projected = {}
    for n in range(1, 9):
        item = probes.obtain(records, "long", n)
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            tree = Path(tmp)
            git(tree, "init", "-q", "-b", "fixture")
            delivery.apply(tree, item["files"])
            head = delivery.capture(tree, "", 0, "Read-only source check")
            history = collect(tree, "fresh", head, "app", "tests", 1800)
            docs = [Indexed.model_validate(d.model_dump()) for d in history.drafts]
            need(len({d.title for d in docs}) == len(docs))
            for style, text in zip(probes.TYPES, item["texts"], strict=True):
                raw_row = rows[n, style]
                exact(raw_row["input"], digest(text))
                projected[n, style] = replay(tree, docs, text, raw_row)
            delivery.tree(tree, item["files"])
    exact(len(projected), 24)
    frozen = digest(list(projected.values()))
    exact(frozen, PROJECTION)
    all_cases = Counter()
    omitted = Counter()
    first = Counter()
    failures = Counter()
    breakdown = Counter()
    order = Counter()
    for (n, _), obs in projected.items():
        label = probes.obtain(records, "long", n, label=True)
        target = sha(label["target"].encode())
        scope = label["scope"]
        kind = reason(obs, target)
        group = scope + "_" + obs["route"]
        all_cases[group] += 1
        for key, seen, project in (
            ("guided", obs["guided"], obs["baseline"]),
            ("candidate", obs["observed"], obs["combined"][:3]),
        ):
            order[key + "_ordered"] += int(seen == project)
            order[key + "_lead"] += int(seen[0] == project[0])
        if target == obs["observed"][0]:
            first[group] += 1
        if kind != "visible":
            omitted[group + "_" + kind] += 1
            if target in obs["baseline"]:
                failures[group + "_" + kind] += 1
                before = obs["ranked"].index(target) + 1 if target in obs["ranked"] else 0
                after = obs["combined"].index(target) + 1 if target in obs["combined"] else 0
                breakdown[f"body_{before}_chosen_{after}"] += 1
    exact(
        order, dict(guided_ordered=23, guided_lead=24, candidate_ordered=24, candidate_lead=24)
    )
    exact(digest(list(projected.values())), frozen)
    for scope in ("scope", "whole"):

        def count(values, scope=scope):
            return sum(v for k, v in values.items() if k.startswith(scope + "_"))

        total = note["long"]["metrics"][scope]["candidate"]["total"]
        exact(
            [count(all_cases), count(first), count(omitted)],
            [total["n"], total["first"], total["n"] - total["three"]],
        )
    print(
        raw(
            dict(
                projection=frozen,
                reproduced_sets=2 * len(projected),
                agreement=order,
                inputs=all_cases,
                first=first,
                missing=omitted,
                guided_only=failures,
                breakdown=breakdown,
            )
        ).decode()
    )


if __name__ == "__main__":
    common.run(main)
