"""Verify source, behaviour and negative controls before any new retrieval measurement."""

import io
import sys
import zipfile
from pathlib import Path

from cairn.dsh_exports import parse_source
from cairn.safety import MAX_FILE, scan
from cloud.codex.p21 import libraries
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
from cloud.codex.p23 import common, custody, sources

from .. import plan
from ..corpus import check_case, path, validate
from . import design, lock, run

HERE = Path(__file__).resolve().parent
RELEASES = "ea8637383db6cabb170db1fad144c29717d1d57bff9c22d5498a38bd570932ec"
REJECTED = ()
PACKAGES = design.cohort(REJECTED)
SPECS = ("corpus.py", "corpus.sh", "fetch.py", "releases.json", "lock.py")
INPUT = Path("/inputs")
COUNT = 4


def version():
    lock.verify()
    return digest(
        [
            lock.LAB,
            lock.GRADER,
            run.contents(HERE, SPECS),
            run.contents(HERE.parent, ("corpus.py", "supervise.py", "fetch.py")),
        ]
    )


def distribution(name):
    path = HERE / "releases.json"
    exact(sha(file(path)), RELEASES)
    releases = load(path)
    exact({k: v["version"] for k, v in releases.items()}, dict(PACKAGES))
    spec = releases[name]

    def get(key):
        item = spec[key]
        data = file(INPUT / item["file"], private=True, limit=item["bytes"])
        exact([len(data), sha(data)], [item["bytes"], item["sha256"]])
        return data

    source = sources.members(get("sdist"), spec["root"])
    wheel = get("bdist_wheel")
    code = {}
    filename = spec["bdist_wheel"]["file"]
    if filename in libraries.TEST_TOOLS:
        exact(sha(wheel), libraries.TEST_TOOLS[filename])
    exact(spec["license"], "MIT")
    with zipfile.ZipFile(io.BytesIO(wheel)) as z:
        paths = libraries.record(z, spec["root"] + ".dist-info")
        license_file = spec["license_file"]
        need(z.read(license_file) == source[Path(license_file).name])
        exact(sha(z.read(license_file)), spec["license_sha256"])
        for p in sorted(paths):
            if p.endswith(".py"):
                b = z.read(p)
                need(
                    p.startswith(name + "/")
                    and len(b) <= MAX_FILE
                    and b == source.get("src/" + p, source.get(p)),
                    "MODULE",
                )
                scan(b)
                need(parse_source(b) is not None, "SYNTAX")
                code["app/" + p] = b.decode()
    exact(len(code), spec["modules"])
    members = [
        p.removeprefix("src/")
        for p in source
        if p.endswith(".py") and p.startswith((name + "/", "src/" + name + "/"))
    ]
    exact(sorted(members), sorted(p.removeprefix("app/") for p in code))
    need(sum(bool(v.strip()) for v in code.values()) >= 5)
    return code, {spec["bdist_wheel"]["file"]: wheel}


def material(test):
    inputs = load(Path("/source/issues.json"), private=True)
    exact(sorted(inputs), sorted(dict(PACKAGES)))
    rows = {}
    names = {}
    lock.verify()
    for p, (name, _) in enumerate(PACKAGES, 1):
        code, wheel = distribution(name)
        table = inputs[name]
        exact(len(table), COUNT)
        subset = {path(name, r) for r in table}
        exact(len(subset), COUNT)
        exact(sorted(r["language"] for r in table), ["en", "en", "zh", "zh"])
        names[name] = dict(
            files=len(code),
            bytes=sum(len(v.encode()) for v in code.values()),
            tree=digest(common.hashes(code)),
        )
        for i in range(COUNT):
            texts, label = check_case(name, table, i, code)
            checks = validate(name, table, i, code, wheel) if test else {}
            print("QUALIFIED" if test else "CHECK", p, i + 1, len(code), flush=True)
            for scope in plan.SCOPES:
                files = {k: v for k, v in code.items() if scope == "whole" or k in subset}
                key = f"{p}-{i + 1}-{scope}"
                subject = dict(
                    files=files, texts=texts, line=f"issue{p}{i + 1}{scope}", report=True
                )
                rows[key] = (subject, label, dict(language=table[i]["language"], tests=checks))
    need(len({t for s, _, _ in rows.values() for t in s["texts"]}) == 48)
    return names, rows


def summary(names, rows):
    return dict(
        version=version(),
        roster=design.intent(),
        rejected=list(REJECTED),
        releases=RELEASES,
        projects=names,
        cases={
            k: dict(
                subjects=digest(subject),
                labels=digest(label),
                texts=[custody.messages({"request": t}) for t in subject["texts"]],
                **detail,
            )
            for k, (subject, label, detail) in rows.items()
        },
    )


def pinned():
    from . import sealed

    note = load(HERE / "corpus.json")
    exact(digest(note), sealed.CORPUS)
    pins = common.attest("p24-follow-corpus", note)
    exact(digest(pins), sealed.ELIGIBLE)
    exact(pins["version"], version())
    exact(pins["roster"], design.intent())
    exact(pins["rejected"], list(REJECTED))
    exact(pins["releases"], RELEASES)
    expected = {f"{p}-{i}-{scope}" for p, i, scope, _ in plan.long_schedule()}
    exact(sorted(pins["cases"]), sorted(expected))
    return pins["cases"]


def scheduled():
    index = pinned()
    exact(sorted(p.name for p in Path("/subjects").iterdir()), sorted(index))
    for p, i, scope, style in plan.long_schedule():
        if style != plan.STYLES[0]:
            continue
        key = f"{p}-{i}-{scope}"
        job = load(Path("/subjects") / key, private=True)
        exact(digest(job), index[key]["subjects"])
        exact([custody.messages({"request": t}) for t in job["texts"]], index[key]["texts"])
        yield (p, i, scope), job


def answers():
    index = pinned()
    exact(sorted(p.name for p in Path("/labels").iterdir()), sorted(index))
    result = {}
    for (p, i, scope), record in scheduled():
        key = f"{p}-{i}-{scope}"
        label = load(Path("/labels") / key, private=True)
        exact(digest(label), index[key]["labels"])
        need({label["target"], label["distractor"]} <= record["files"].keys())
        result[p, i, scope] = label
        if scope == "whole":
            exact(result[p, i, "limited"], label)
            exact(index[key]["texts"], index[f"{p}-{i}-limited"]["texts"])
    return result


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    lock.verify()
    need(mode in ("screen", "seal", "check"))
    out = common.OUT
    directory(out)
    create = mode != "check"
    need(not create or not list(out.iterdir()), "NOT_EMPTY")
    names, rows = material(True)
    data = summary(names, rows)
    if mode == "screen":
        save(out / "eligibility", data)
        print("SCREEN", digest(data), flush=True)
        return
    expected = load(Path("/screen/eligibility"), private=True)
    exact(expected, data, "RECHECK")
    for role, idx in (("subjects", 0), ("labels", 1)):
        folder = out / role
        if create:
            folder.mkdir(mode=0o700)
        directory(folder)
        for key, row in rows.items():
            if create:
                save(folder / key, row[idx])
            exact(load(folder / key, private=True), row[idx])
        exact(sorted(f.name for f in folder.iterdir()), sorted(rows))
    if create:
        save(out / "corpus.json", common.attested("p24-follow-corpus", data))
    record = load(out / "corpus.json", private=True)
    exact(common.attest("p24-follow-corpus", record), data)
    exact(sorted(f.name for f in out.iterdir()), ["corpus.json", "labels", "subjects"])
    print("CORPUS", digest(record), flush=True)


if __name__ == "__main__":
    common.run(main)
