"""Last development comparison on known historical material. Never act on the cues."""

import sys

from cairn.dsh_recall import Recall
from cairn.dsh_search import focus
from cairn_continuity import reports
from cloud.codex.p21.core import digest, disconnected, exact, file, load, need, raw, sha

from . import ablation, field, headings, lab, labels, remaining, sample, signals

SOURCES = {
    "E": ("headings.json", ablation.REFERENCE, field.INPUTS),
    "G": (
        "repair-unseen.json",
        "7f34cc967878bfa2ca3908689e546c47d327594c15e031aee6383239e29de314",
        sample.INPUTS,
    ),
    "M": (
        "remaining-unseen.json",
        "4028d4e4465862fadaae569dca791284cb28c657658b8162874cee0f2a4867a5",
        remaining.INPUTS,
    ),
}
FIELDS = ("base", "candidate", "marked_base", "marked_candidate")


def version():
    return digest(
        [
            SOURCES,
            labels.identity(),
            ablation.version(),
            {
                k: sha(file(lab.HERE / k))
                for k in ("signals.py", "cue_study.py", "cue_study.sh")
            },
        ]
    )


def registered(tag):
    key, expected, _ = SOURCES[tag]
    path = lab.HERE / key
    exact(sha(file(path)), expected)
    rows = load(path)["rows"]
    if tag == "E":
        return [v["J"] for v in rows]
    return [r["candidate"]["rank"] if r["status"] == "OK" else None for r in rows["original"]]


def perturbation(scope, facts, task):
    names = {
        line.partition(":")[0].rpartition(".")[2]
        for record in facts
        for line in record.body.splitlines()
    }
    choices = {s for s in names if signals.PUBLIC.fullmatch(s) and s not in task}
    need(choices, "NO_CONTROL")
    name = min(choices, key=lambda s: digest(["offline-cue", s]))
    return (
        task
        + f"\n\n\x60\x60\x60python\nimport {scope} as probe_api\nsample = probe_api.{name}()\n\x60\x60\x60"
    )


def views(root, task, scope, facts):
    text = focus(Recall(task=task, details=True, max_bytes=3672).task)
    job = reports.intent(text)
    need(job.report or job.names or job.excluded)
    other, size = signals.extend(job, text, scope, facts)

    def rank(item):
        _, results = reports.choices(root, facts, item, ())
        return [r.record.title for r in results[:3]]

    base = rank(job)
    return base, (rank(other) if size else base), size


def measure(tag, n, case):
    folder = field.SUBJECTS / tag / f"{n:02d}"
    item, tree, scope = field.subject(folder, n, django_count=labels.SIZES[tag][0])
    exact([item["project"], item["task"]], [case["project"], case["text"]])
    facts = headings.locators(tree)
    task = item["task"]
    probe = perturbation(scope, facts, task)
    root = folder / "code"
    original, candidate, size = views(root, task, scope, facts)
    changed, alt, marked = views(root, probe, scope, facts)
    target = case["target"]
    ranks = [ablation.match(paths, target) for paths in (original, candidate, changed, alt)]
    return dict(
        tag=tag,
        n=n,
        size=size,
        marked=marked,
        base_stable=original == changed,
        candidate_stable=candidate == alt,
        **dict(zip(FIELDS, ranks, strict=True)),
    )


def compare(group, previous, current):
    def hits(key, depth):
        return {r["n"] for r in group if 0 < r[key] <= depth}

    out = {}
    for depth in (1, 3):
        a, b = hits(previous, depth), hits(current, depth)
        out[str(depth)] = dict(
            before=len(a), after=len(b), gains=sorted(b - a), losses=sorted(a - b)
        )
    return out


def summarize(rows):
    result = {}
    offset = 0
    for tag in SOURCES:
        ref = registered(tag)
        exact([i for i, value in enumerate(ref, 1) if value is None], [8] if tag == "M" else [])
        for scope, ids in (
            ("django", range(1, labels.SIZES[tag][0] + 1)),
            ("packages", range(labels.SIZES[tag][0] + 1, len(ref) + 1)),
        ):
            group = []
            for n in ids:
                if ref[n - 1] is None:
                    continue
                need(offset < len(rows))
                row = rows[offset]
                offset += 1
                exact(
                    sorted(row),
                    sorted(
                        [
                            "tag",
                            "n",
                            "size",
                            "marked",
                            "base_stable",
                            "candidate_stable",
                            *FIELDS,
                        ]
                    ),
                )
                exact(
                    [row["tag"], row["n"], row["base"]], [tag, n, ref[n - 1]], "ORIGINAL_RANK"
                )
                for key in FIELDS:
                    need(type(row[key]) is int and 0 <= row[key] <= 3)
                for key in ("size", "marked"):
                    need(type(row[key]) is int and 0 <= row[key] <= 8)
                if not row["size"]:
                    exact(row["base"], row["candidate"])
                if not row["marked"]:
                    exact(row["marked_base"], row["marked_candidate"])
                for key in ("base", "candidate"):
                    need(type(row[key + "_stable"]) is bool)
                    if row[key + "_stable"]:
                        exact(row[key], row["marked_" + key])
                group.append(row)
            result[tag + "_" + scope] = dict(
                assigned=len(ids),
                n=len(group),
                extended=sum(bool(r["size"]) for r in group),
                probe_extended=sum(bool(r["marked"]) for r in group),
                original=compare(group, "base", "candidate"),
                base_stable=sum(r["base_stable"] for r in group),
                candidate_stable=sum(r["candidate_stable"] for r in group),
                base_probe=compare(group, "base", "marked_base"),
                candidate_probe=compare(group, "candidate", "marked_candidate"),
            )
    exact([offset, len(rows)], [55, 55])
    return result


def review(data):
    exact(sorted(data), sorted(["version", "rows", "results", "clients", "development"]))
    exact([data["version"], data["clients"], data["development"]], [version(), 0, True])
    result = summarize(data["rows"])
    exact(data["results"], result)
    return result


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("score", "audit"))
    code = version()
    groups = labels.cohorts()
    rows = []
    for tag, cases in groups.items():
        folder = field.SUBJECTS / tag
        paths = [folder / f"{n:02d}" for n in range(1, len(cases) + 1)]
        exact(sorted(p.name for p in folder.iterdir()), [p.name for p in paths])
        exact(digest([load(p / "request.json", private=True) for p in paths]), SOURCES[tag][2])
        for n, (prior, case) in enumerate(zip(registered(tag), cases, strict=True), 1):
            if prior is not None:
                rows.append(measure(tag, n, case))
    data = dict(version=code, development=True, clients=0, rows=rows, results=summarize(rows))
    review(data)
    if mode == "audit":
        exact(load(lab.HERE / "cue_study.json"), data)
        print("CUES", digest(data), flush=True)
    else:
        print(raw(data).decode())


if __name__ == "__main__":
    lab.isolated(main)
