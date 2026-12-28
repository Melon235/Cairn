"""Last eligible issue/base pairs in this pool. Target files may have been seen before."""

from collections import Counter

from cloud.codex.p20 import confirm
from cloud.codex.p21.core import exact, need, sha

from . import sample, selection

PREFIX = b"Cairn-2.2-remaining-v1\0"
TRIALS = sample.TRIALS
COUNT = 10
DJANGO = 4
PROJECTS = {
    selection.DJ: 4,
    "matplotlib/matplotlib": 3,
    "scikit-learn/scikit-learn": 1,
    "sphinx-doc/sphinx": 2,
}
PLAN = "49d3c9c5e36b2471516e4d92081969ed39df16e9231123a76e514a4bf72ca7fd"
PROMPTS = "3d45e7d565be93610ac288f3d31734975207c3978aa1dc852625e379ff6c331d"
INPUTS = "e054963557d7e609bf778570653396fc237495f0c55550726fd02ef547a0aabd"
LOCKS = "95d5e3a3176d10ef3cee5f12873d10e6c50263ee8c3262ee3b9d0c662668a032"
FILES = 1138
LABELS = (6, 8)
FAMILIAR = [1, 1, 1, 1, 1, 1, 1, 1, 0, 1]


def projects():
    return [k for k, v in PROJECTS.items() for _ in range(v)]


def choose(all_cases, exclusions):
    used = {k: {r[k] for r in exclusions} for k in ("identity", "base", "text")}
    seen = {(r["project"], r["target"]) for r in exclusions}
    eligible = [
        r
        for r in all_cases
        if confirm.SYMBOL.search(r["text"]) and all(r[k] not in used[k] for k in used)
    ]
    order = [selection.DJ, *confirm.ROOTS]
    eligible.sort(
        key=lambda r: (order.index(r["project"]), sha(PREFIX + r["identity"].encode()))
    )
    for key in used:
        exact(len(set(r[key] for r in eligible)), len(eligible), "DUPLICATE_CASE")
    need(len({(r["project"], r["target"]) for r in eligible}) == len(eligible))
    return eligible, [int((r["project"], r["target"]) in seen) for r in eligible]


def series(base):
    previous, all_cases, unused = selection.candidates(base, partitions=True)
    exact(selection.plan(all_cases), selection.PLAN)
    disjoint = sample.sample(unused)
    exact(sample.commitment(disjoint), sample.PLAN)
    return choose(all_cases, previous + selection.select(all_cases) + disjoint)


def locked(base):
    items, known = series(base)
    exact(sample.commitment(items), PLAN)
    exact(known, FAMILIAR)
    exact(len(items), COUNT)
    exact([r["project"] for r in items], projects())
    exact(Counter(r["project"] for r in items), PROJECTS)
    exact(tuple(sum(len(r[k]) for r in items[:DJANGO]) for k in ("failed", "controls")), LABELS)
    return items
