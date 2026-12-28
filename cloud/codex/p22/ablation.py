"""Post-opening diagnostic. Only ranking views, no client, default switch or new issues."""

import sys
from dataclasses import replace

from cairn.dsh_recall import Recall
from cairn.dsh_search import focus
from cairn_continuity import reports
from cloud.codex.p20.blind import acquire
from cloud.codex.p21.core import ROOT, digest, disconnected, exact, file, load, need, raw, sha

from . import field, headings, lab, selection, variations

REFERENCE = "085ec7091c7ec8854e51cf704f3c32c9b3fa84f3393d83a261eac61d8ceac260"
OPTIONS = ("filtered_title", "filtered", "unfiltered_title", "unfiltered")


def version():
    reader = sha(file(ROOT / "src/cairn_continuity/reports.py"))
    exact(reader, "4addd1d306d8956b85afa549004a1138d210c462e348f2ef52b3ea2036dc3b2a")
    return digest(
        [
            {
                name: sha(file(lab.HERE / name))
                for name in (
                    "ablation.py",
                    "ablation.sh",
                    "headings.py",
                    "archive.py",
                    "selection.py",
                    "variations.py",
                    "field.py",
                )
            },
            reader,
            REFERENCE,
        ]
    )


def project(root, records, text, plain):
    # Both rankers take the same intent from the final reader. The older
    # pinned ranker runs the matching body policy without an extra title vote.
    job = reports.intent(text)
    need(job.report or job.names or job.excluded)
    other = replace(job, subject=text) if job.report else job
    result = {}
    for option in OPTIONS:
        classifier = reports if option.endswith("_title") else plain
        view = other if option.startswith("unfiltered") else job
        _, ranked = classifier.choices(root, records, view, ())
        result[option] = [item.record.title for item in ranked[:3]]
    return result


def match(paths, target):
    return paths.index(target) + 1 if target in paths else 0


def measure(n, case, plain):
    path = field.SUBJECTS / f"{n:02d}"
    item, tree, _ = field.subject(path, n)
    exact([item["project"], item["task"]], [case["project"], case["text"]])
    facts = headings.locators(tree)
    views = []
    for trial in ("original", "example"):
        task = variations.prompt(item["task"], n, trial, tree)
        text = focus(Recall(task=task, details=True, max_bytes=3672).task)
        views.append(project(path / "code", facts, text, plain))
    before, after = views
    target = case["target"]
    return dict(
        n=n,
        views={
            key: dict(
                original=match(before[key], target),
                example=match(after[key], target),
                same_files=before[key] == after[key],
            )
            for key in OPTIONS
        },
    )


def table(rows):
    result = {}

    def matched(row, view, trial, depth):
        return 0 < row["views"][view][trial] <= depth

    for option in OPTIONS:
        counts = dict(same_files=sum(r["views"][option]["same_files"] for r in rows))
        for depth in (1, 3):
            initial = {r["n"] for r in rows if matched(r, OPTIONS[0], "original", depth)}
            observed = {r["n"] for r in rows if matched(r, option, "original", depth)}
            added = {r["n"] for r in rows if matched(r, option, "example", depth)}
            counts[str(depth)] = dict(
                original=len(observed),
                example=len(added),
                over_final=sorted(observed - initial),
                under_final=sorted(initial - observed),
                example_gains=len(added - observed),
                example_losses=len(observed - added),
            )
        result[option] = counts
    return result


def summarize(rows):
    ref = lab.HERE / "headings.json"
    exact(sha(file(ref)), REFERENCE)
    reference = load(ref)["rows"]
    exact([r["n"] for r in rows], list(range(1, 31)))
    for r, base in zip(rows, reference, strict=True):
        exact(sorted(r), ["n", "views"])
        exact(sorted(r["views"]), sorted(OPTIONS))
        for v in r["views"].values():
            exact(sorted(v), ["example", "original", "same_files"])
            need(type(v["same_files"]) is bool)
            need(all(type(v[k]) is int and 0 <= v[k] <= 3 for k in ("original", "example")))
            if v["same_files"]:
                exact(v["original"], v["example"])
        exact(r["views"][OPTIONS[0]]["original"], base["J"], "BASELINE_CHANGED")
    return dict(django=table(rows[:12]), packages=table(rows[12:]))


def review(data):
    exact(sorted(data), sorted(["development", "clients", "version", "rows", "results"]))
    exact([data["development"], data["clients"], data["version"]], [True, 0, version()])
    results = summarize(data["rows"])
    exact(data["results"], results)
    return results


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("score", "audit"))
    code = version()
    plain = headings.previous("F")
    cases = selection.locked(acquire.BASE)
    rows = [measure(n, case, plain) for n, case in enumerate(cases, 1)]
    result = dict(development=True, clients=0, version=code, rows=rows, results=summarize(rows))
    review(result)
    if mode == "audit":
        exact(result, load(lab.HERE / "ablation.json"))
        print("ABLATION", digest(result), flush=True)
    else:
        print(raw(result).decode())


if __name__ == "__main__":
    lab.isolated(main)
