"""Open the disjoint cohort only after the 48 installed sessions have closed."""

import sys
from collections import Counter
from pathlib import Path

from cloud.codex.p20.blind import acquire, judge, packet
from cloud.codex.p21.core import (
    digest,
    directory,
    disconnected,
    exact,
    file,
    need,
    sha,
)

from . import (
    field,
    lab,
    materials,
    remaining,
    reservoir,
    sample,
    unseen,
    upstream,
    variations,
    verdict,
)

LOCATION = "unseen.json"
CONTROL = "paired.json"


def identity():
    return digest(
        [
            upstream.grader(),
            {n: sha(file(lab.HERE / n)) for n in ("verdict.py", "paired.py", "paired.sh")},
        ]
    )


def evaluate(marker, records, cohort=sample):
    exact(marker["sample"], cohort.PLAN)
    cases = cohort.locked(acquire.BASE)
    manifest = reservoir.locks(cohort)
    exact(sorted(manifest), sorted(case["base"] for case in cases))
    exact(
        sorted(p.name for p in upstream.ARCHIVES.iterdir()),
        sorted(k + ".tar.gz" for k in manifest),
    )
    exact(sorted(records), sorted(unseen.schedule(cohort)))
    rows = {t: [] for t in cohort.TRIALS}
    for n, case in enumerate(cases, 1):
        base = case["base"]
        path = upstream.ARCHIVES / (base + ".tar.gz")
        exact(acquire.checksum(path), manifest[base])
        tree = materials.tree(path, case["project"], base, case.get("group"))
        raw = case["text"]
        info = dict(ordinal=n, project=case["project"], task=raw, tree=packet.inventory(tree))
        materials.check(field.SUBJECTS / f"{n:02d}", info, tree)
        for t in cohort.TRIALS:
            text = variations.prompt(raw, n, t, tree)
            rows[t].append(
                verdict.row(n, t, case, tree, text, records[n, t], records[n, "original"])
            )
    output = dict(
        seal=marker, grader=identity(), rows=rows, results=verdict.summarize(rows, cohort)
    )
    return output, cases[: cohort.DJANGO], manifest


def summary(pairs, cohort=sample):
    need(cohort in (sample, remaining))
    exact([r["n"] for r in pairs], list(range(1, cohort.DJANGO + 1)))
    exact(
        [sum(r[k] for r in pairs) for k in ("defects", "controls")],
        [6, 6] if cohort is sample else list(remaining.LABELS),
    )
    verdicts = []
    sides = 0
    results = {s: Counter() for s in judge.SIDES}
    passed = {s: 0 for s in judge.SIDES}
    for r in pairs:
        exact(sorted(r), sorted(["n", "defects", "controls", "pair", "outcome"]))
        size = r["defects"]
        need(
            type(size) is int and size > 0 and type(r["controls"]) is int and r["controls"] == 2
        )
        # Reuse the exact upstream gate. Only cardinalities are needed to check
        # the public label-free event vectors, never the names of the tests.
        outcome = judge.verify(r["pair"], dict(failed=range(size), controls=range(2)))
        exact(outcome, r["outcome"])
        verdicts.append(outcome)
        for s in judge.SIDES:
            result = r["pair"][s]
            if result["phase"] == "RAN":
                sides += 1
                results[s].update(result["events"][:size])
                passed[s] += result["events"][size:].count("PASS")
    return dict(
        outcomes=dict(Counter(verdicts)),
        sides=sides,
        events=results,
        controls_pass=passed,
        all_verified=all(x == "VERIFIED" for x in verdicts),
    )


def reproduction(cases, manifest, root, mode, cohort=sample):
    link = root
    rows = []
    names = [LOCATION, CONTROL]
    for n, case in enumerate(cases, 1):
        pair = {}
        for s in judge.SIDES:
            name = f"{n:02d}-{s}.json"
            names.append(name)
            path = upstream.GRADED / name
            meta = dict(n=n, side=s, previous=link, source=manifest[case["base"]])
            if mode == "grade" and not path.exists():
                data = upstream.installed(case, meta["source"], s == "fixed")
                field.commit(path, dict(meta, record=data))
            sealed = field.sealed(path)
            exact(sealed, dict(meta, record=sealed["record"]))
            item = sealed["record"]
            judge.validate_side(item, len(case["failed"]) + len(case["controls"]))
            if item["phase"] == "RAN":
                exact(sorted(item), ["events", "exit", "extra", "phase", "tests", "wheel"])
            if mode == "rebuild":
                exact(upstream.installed(case, meta["source"], s == "fixed"), item)
            pair[s] = item
            link = digest(sealed)
            if mode != "audit":
                print("INSTALLED", n, s, item["phase"], flush=True)
        rows.append(
            dict(
                n=n,
                defects=len(case["failed"]),
                controls=len(case["controls"]),
                pair=pair,
                outcome=judge.verify(pair, case),
            )
        )
    output = dict(locations=root, seal=link, rows=rows, results=summary(rows, cohort))
    upstream.compare(CONTROL, output, mode == "grade")
    exact(sorted(p.name for p in upstream.GRADED.iterdir()), sorted(names))
    print("PAIRED", len(rows), digest(output), flush=True)


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    cohort = remaining if mode.startswith("remaining-") else sample
    mode = mode.removeprefix("remaining-")
    need(mode in ("grade", "audit", "rebuild"))
    directory(upstream.GRADED)
    directory(upstream.ARCHIVES)
    marker, records = unseen.chain(Path("/audit"), cohort=cohort)
    output, cases, manifest = evaluate(marker, records, cohort)
    upstream.compare(LOCATION, output, mode == "grade")
    print("NAVIGATION", marker["count"], digest(output), flush=True)
    reproduction(cases, manifest, digest(output), mode, cohort)


if __name__ == "__main__":
    lab.isolated(main)
