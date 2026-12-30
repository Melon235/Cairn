"""Prove the prior delivery and each alternative on fresh, offline installed programs."""

import ast
import sys
import tempfile
from pathlib import Path

from cairn.git import git
from cairn.safety import scan
from cloud.codex.p21 import packet
from cloud.codex.p21.core import (
    digest,
    directory,
    disconnected,
    exact,
    file,
    load,
    need,
    save,
    sha,
)
from cloud.codex.p23 import common, distribution

from . import choice, lock, measure, plan

HERE = Path(__file__).resolve().parent
ROLES = ("subjects", "prior", "labels")
INPUTS = "88f4aa7544cc5f5637d329513f21d939275f9f6e18b3bdbf2ed338bbcb787d0d"
PROJECT = "navbench"
INITIAL = "Package both commands"
DELIVERY = "Align both limits"


def version():
    exact(measure.identity(), lock.LAB)
    return digest(
        [
            lock.LAB,
            {
                k: sha(file(HERE / k))
                for k in ("material.py", "material.sh", "choice.py", "lock.py", "supervise.py")
            },
            common.fingerprint(["distribution.py", "guest.py", "common.py"]),
        ]
    )


def inventory(files):
    manifest = files[packet.MANIFEST]
    card, options = choice.board(manifest, files[choice.CARD])
    paths = sorted(options)
    need(Path(paths[0]).name == Path(paths[1]).name)
    for p in paths:
        names = [v.name for v in ast.parse(files[p]).body if isinstance(v, ast.FunctionDef)]
        exact(names, [options[p]["symbol"], "main"])
    return card, options


def installed(files, tests, target=None, *, initial=False, reverse=False):
    """Grade both scripts. Do not consult any edited example, command output or score file as an oracle."""
    _, options = inventory(files)
    need(not target or target in options)
    rows = {}
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        t = Path(tmp)
        package = distribution.build(t, files)
        with distribution.installed(t, package, t / "data") as invoke:
            for p in sorted(options, reverse=reverse):
                role = "original" if initial else ("updated" if p == target else "current")
                cmd = options[p]["command"]
                for i in sorted(range(len(tests)), reverse=reverse):
                    case = tests[i]
                    result = invoke(cmd, case["request"])
                    key = digest([p, i])
                    rows[key] = [digest(result), digest(result) == digest(case[role])]
    return dict(
        wheel=package[2],
        answers=digest(rows),
        checks=len(rows),
        failures=sum(not right for _, right in rows.values()),
    )


def commits(repo, job):
    # The installed worker and a separate verifier independently reconstruct the same two commits.
    from cloud.codex.p21 import delivery

    repo.mkdir(mode=0o700)
    git(repo, "init", "-q", "-b", "fixture")
    delivery.apply(repo, job["before"])
    base = delivery.capture(repo, "", 0, INITIAL)
    delivery.apply(repo, job["delta"])
    current = delivery.capture(repo, base, 1, DELIVERY)
    delivery.tree(repo, job["before"] | job["delta"])
    need(not git(repo, "remote") and not (repo / ".git/objects/info/alternates").exists())
    exact(git(repo, "rev-list", "--count", "--all").decode().strip(), "2")
    return base, current


def prepare(record):
    exact(sorted(record), ["id", "labels", "prior", "subject"])
    prior = record["prior"]
    subject = record["subject"]
    label = record["labels"]
    exact(sorted(subject), ["before", "delta", "tasks"])
    exact(sorted(label), ["targets", "tests"])
    files = subject["before"] | subject["delta"]
    exact(sorted(files), sorted(subject["before"]))
    card, options = inventory(files)
    keys = sorted(options)
    exact(sorted(subject["delta"]), keys)
    need(prior["primary"] in options)
    exact(len(subject["tasks"]), len(plan.QUERIES))
    exact(len(set(subject["tasks"])), len(plan.QUERIES))
    for body in (*files.values(), *subject["tasks"], prior["task"]):
        scan(body.encode())
    targets = label["targets"]
    tests = label["tests"]
    exact(len(targets), len(plan.QUERIES))
    need(set(targets) == set(keys) | {None})
    exact(
        targets[:4],
        [prior["primary"], next(p for p in keys if p != prior["primary"]), None, None],
    )
    need(targets[4] and targets[5])
    exact(len(tests), 9)
    exact(len({digest(c["request"]) for c in tests}), len(tests))
    distinct = [c for c in tests if c["current"] != c["updated"]]
    exact(len(distinct), 1)
    exact(
        card["example"],
        dict(request=distinct[0]["request"], expected=distinct[0]["updated"][1]),
    )
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        start, head = commits(Path(tmp) / "work", subject)
    original = installed(subject["before"], tests, initial=True)
    current = installed(files, tests)
    exact([original["failures"], current["failures"]], [0, 0])
    need(original["wheel"] != current["wheel"] and original["answers"] != current["answers"])
    alternatives = []
    for p in keys:
        change = choice.patch(p, files[p], files[packet.MANIFEST], files[choice.CARD])
        valid = installed(files | change, tests, p)
        exact([valid["failures"], valid["checks"]], [0, 18])
        alternatives.append(valid)
    exact(len({z["wheel"] for z in (original, current, *alternatives)}), 4)
    exact(len({z["answers"] for z in (original, current, *alternatives)}), 4)
    return dict(
        initial=start,
        commit=head,
        visible=digest(common.hashes(files)),
        original=original,
        current=current,
        alternatives=alternatives,
        tasks=[digest(t) for t in subject["tasks"]],
    )


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("prepare", "check"))
    create = mode == "prepare"
    out = common.OUT
    directory(out)
    need(not create or not list(out.iterdir()), "NOT_EMPTY")
    cases = load(Path("/source/problems.json"), private=True)
    exact(digest(cases), INPUTS)
    exact([c["id"] for c in cases], [1, 2, 3, 4])
    for role in ROLES:
        if create:
            (out / role).mkdir(mode=0o700)
        directory(out / role)
    proofs = {}
    for c in cases:
        name = str(c["id"])
        info = prepare(c)
        for role in ROLES:
            data = c["subject" if role == "subjects" else role]
            destination = out / role / name
            if create:
                save(destination, data)
            exact(load(destination, private=True), data)
            info[role] = digest(data)
        proofs[name] = info
        print("VALIDATED", name, flush=True)
    for role in ROLES:
        exact(sorted(f.name for f in (out / role).iterdir()), sorted(proofs))
    summary = dict(version=version(), inputs=INPUTS, projects=proofs)
    path = out / "applications.json"
    if create:
        save(path, common.attested("p24-programs", summary))
    note = load(path, private=True)
    exact(common.attest("p24-programs", note), summary)
    exact(sorted(p.name for p in out.iterdir()), sorted([*ROLES, "applications.json"]))
    print("APPLICATIONS", digest(note), flush=True)


if __name__ == "__main__":
    common.run(main)
