"""One installed dsh session per ticket and condition. Seal all sessions before grading."""

import fcntl
import os
import sys
from pathlib import Path

from cloud.codex.p21.core import digest, directory, disconnected, exact, file, load, need, sha

from . import field, lab, remaining, sample, variations


def version():
    code = (
        "unseen.py",
        "sample.py",
        "remaining.py",
        "remaining_archives.json",
        "opening.py",
        "variations.py",
        "onsite.py",
        "reservoir.py",
        "new_archives.json",
    )
    return digest(
        [
            field.version(),
            sample.PLAN,
            sample.INPUTS,
            {k: sha(file(lab.HERE / k)) for k in code},
        ]
    )


def schedule(cohort=sample):
    need(cohort in (sample, remaining))
    # Close all originals before the controlled variants. No shared working tree.
    return [(n, t) for t in cohort.TRIALS for n in range(1, cohort.COUNT + 1)]


def subjects(cohort=sample):
    need(cohort in (sample, remaining))
    directory(field.SUBJECTS)
    labels = [f"{i:02d}" for i in range(1, cohort.COUNT + 1)]
    exact(sorted(p.name for p in field.SUBJECTS.iterdir()), labels)
    items = [load(field.SUBJECTS / name / "request.json", private=True) for name in labels]
    exact(digest(items), cohort.INPUTS)
    exact([item["project"] for item in items], cohort.projects())
    prompts = []
    for n, item in enumerate(items, 1):
        info, tree, _ = field.subject(
            field.SUBJECTS / f"{n:02d}", n, django_count=cohort.DJANGO
        )
        exact(item, info)
        prompts.extend(
            digest(variations.prompt(info["task"], n, t, tree)) for t in cohort.TRIALS
        )
    exact(digest(prompts), cohort.PROMPTS)
    return items


def issue(folder, i, meta, text, tree, scope, capture):
    start = folder / f"{i:02d}.intent"
    finish = folder / f"{i:02d}.json"
    if capture and not finish.exists():
        if start.exists():
            exact(field.sealed(start), meta)
            item = dict(observation=dict(status="INTERRUPTED"), image=None)
        else:
            field.commit(start, meta)
            print("START", i, flush=True)
            try:
                item = field.live(dict(task=text), tree, scope, page=True)
            except Exception:
                item = dict(observation=dict(status="INFRA"), image=None)
        exact(meta["version"], version())
        field.commit(finish, dict(entry=item, intent=digest(meta)))
    exact(field.sealed(start), meta)
    entry = field.sealed(finish)
    item = entry["entry"]
    exact(entry, dict(entry=item, intent=digest(meta)))
    exact(sorted(item), ["image", "observation"])
    field.validate(item["observation"], text, tree, page=True)
    need((item["image"] is None) == (item["observation"]["status"] in {"INTERRUPTED", "INFRA"}))
    return entry


def chain(folder, *, capture=False, cohort=sample):
    directory(folder)
    plan = schedule(cohort)
    items = subjects(cohort)
    names = [
        "start.json",
        *[f"{i:02d}.{s}" for i in range(1, len(plan) + 1) for s in ("intent", "json")],
        "complete.json",
    ]
    existing = {p.name for p in folder.iterdir()}
    need(existing == set(names[: len(existing)]))
    code = version()
    start = dict(version=code, sample=cohort.PLAN, inputs=cohort.INPUTS, schedule=digest(plan))
    if capture and not (folder / names[0]).exists():
        field.commit(folder / names[0], start)
    exact(field.sealed(folder / names[0]), start)
    link = digest(start)
    records = {}
    installed = None
    for i, (n, trial) in enumerate(plan, 1):
        info, tree, scope = field.subject(
            field.SUBJECTS / f"{n:02d}", n, django_count=cohort.DJANGO
        )
        exact(info, items[n - 1])
        text = variations.prompt(info["task"], n, trial, tree)
        meta = dict(
            number=i,
            n=n,
            trial=trial,
            version=code,
            source=digest(info),
            text=digest(text),
            previous=link,
        )
        entry = issue(folder, i, meta, text, tree, scope, capture)
        image = entry["entry"]["image"]
        if image is not None:
            if installed is None:
                installed = image
            exact(image, installed)
        link = digest(entry)
        records[n, trial] = entry["entry"]["observation"]
        if capture:
            print("SEALED", i, link[:12], flush=True)
    end = dict(
        version=code, sample=cohort.PLAN, chain=link, installation=installed, count=len(records)
    )
    if capture and not (folder / names[-1]).exists():
        field.commit(folder / names[-1], end)
    exact(field.sealed(folder / names[-1]), end)
    exact(sorted(p.name for p in folder.iterdir()), sorted(names))
    return end, records


def smoke():
    tree = {
        "sample/bill.py": b"# demo\n\ndef invoice_sum(): return 42\n",
        "sample/noise.py": b"def debug_flag(): return False\n",
    }
    for n, original in enumerate(
        ("Find invoice_sum", "Cafe\u0301\r\n\u67e5\u627e invoice_sum"), 1
    ):
        for t in sample.TRIALS:
            text = variations.prompt(original, n, t, tree)
            data = field.live(dict(task=text), tree, "sample", page=True)["observation"]
            exact(data["status"], "OK", "WIRE_SMOKE")
            row = data["row"]
            if t == "missing":
                exact([row["route"], row["messages"], row["opened"]], ["ABSENT", 1, []])
            else:
                exact([row["route"], row["messages"]], ["SYMBOL", 3])
                exact(row["opened"][0][0], sha(b"sample/bill.py"))
                exact(row["opened"][0][2], 3)
            print("SMOKE", n, t, flush=True)


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    for name in ("/keys", "/archives", "/audit", "/workspace/cairn-progress", "/graded"):
        need(not Path(name).exists())
    if mode == "unseen-smoke":
        need(not field.SUBJECTS.exists() and not field.OUTPUT.exists())
        return smoke()
    need(mode in ("unseen", "remaining"))
    cohort = remaining if mode == "remaining" else sample
    fd = os.open(field.OUTPUT, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        end, _ = chain(field.OUTPUT, capture=True, cohort=cohort)
        print("OBSERVED", end["count"], end["chain"], flush=True)
    finally:
        os.close(fd)


if __name__ == "__main__":
    lab.isolated(main)
