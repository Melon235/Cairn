"""Verify source, behaviour and negative controls before any new retrieval measurement."""

import ast
import io
import sys
import tempfile
import zipfile
from pathlib import Path

from cairn.dsh_exports import parse_source
from cairn.dsh_syntax import _definitions
from cairn.safety import MAX_FILE, scan
from cloud.codex.p21 import boxes, libraries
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

from . import lock, measure, plan

HERE = Path(__file__).resolve().parent
RELEASES = "5bd20f1edfef63208863392251b06e6fca626754912cb9173631939019d4ed0f"
SPECS = ("corpus.py", "corpus.sh", "fetch.py", "releases.json", "supervise.py", "lock.py")
INPUT = Path("/inputs")
COUNT = 4


def version():
    exact(measure.source(), lock.READER)
    exact(measure.identity(), lock.LAB)
    exact(sha(file(HERE / "grade.py")), lock.GRADER)
    return digest([lock.LAB, lock.GRADER, {k: sha(file(HERE / k)) for k in SPECS}])


def distribution(name):
    path = HERE / "releases.json"
    exact(sha(file(path)), RELEASES)
    releases = load(path)
    exact({k: v["version"] for k, v in releases.items()}, dict(plan.PACKAGES))
    spec = releases[name]

    def get(key):
        item = spec[key]
        data = file(INPUT / item["file"], private=True, limit=item["bytes"])
        exact([len(data), sha(data)], [item["bytes"], item["sha256"]])
        return data

    source = sources.members(get("sdist"), spec["root"])
    wheel = get("bdist_wheel")
    code = {}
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
    return code, {spec["bdist_wheel"]["file"]: wheel}


def path(name, row):
    return "app/" + name + "/" + row["file"] + ".py"


def check_case(name, table, index, files):
    row = table[index]
    exact(sorted(row), ["body", "file", "language", "noise", "proof", "symbol"])
    need(row["language"] in ("en", "zh"))
    need(type(row["noise"]) is int and 1 <= row["noise"] <= 4 and row["noise"] != index + 1)
    other = table[row["noise"] - 1]
    target = path(name, row)
    decoy = path(name, other)
    need(target in files and decoy in files and target != decoy)
    body, example, noise = row["body"], row["proof"], other["proof"]
    need(900 <= len(body.encode()) <= 4096 and 2 <= len(body.splitlines()) <= 16)
    need(row["symbol"] not in body and ".py" not in body and row["file"] + ".py" not in body)
    for snippet in (example, noise):
        scan(snippet.encode())
        need(len(snippet.encode()) <= 1500 and "```" not in snippet)
        tree = ast.parse(snippet)
        need(any(isinstance(node, ast.Assert) for node in tree.body))
        # Source is authored specifically for isolated local execution.
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                need(node.level == 0 and node.module.split(".")[0] == name)
            if isinstance(node, ast.Import):
                need(all(r.name.split(".")[0] == name for r in node.names))
    definitions = [
        line
        for line, _ in _definitions(ast.parse(files[target]))
        if line.partition(":")[0] == row["symbol"]
    ]
    exact(len(definitions), 1, "ORIGIN")
    label = dict(target=target, distractor=decoy, definition=sha(definitions[0].encode()))
    title = "最小复现" if row["language"] == "zh" else "Steps to reproduce"
    distract = (
        "同一个终端里另一项无关检查"
        if row["language"] == "zh"
        else "Unrelated diagnostic from the same terminal"
    )
    active = body + f"\n\n{title}\n```python\n{example}\n```"
    extra = active + f"\n\n{distract}\n```python\n{noise}\n```"
    texts = [body, active, extra]
    for text in texts:
        scan(text.encode())
    return texts, label


def test_module(filename, checksum, symbol, source, mode):
    """Trace the installed function and independently interrupt it on entry."""
    block = "\n".join("    " + line for line in source.splitlines())
    return f"""import sys
import hashlib
from pathlib import Path


def operation():
{block}


class Interrupted(Exception):
    pass


def test_installed():
    expected = Path(sys.prefix)/"lib/python3.11/site-packages"/{filename!r}
    assert expected.resolve()==expected and expected.is_file()
    assert hashlib.sha256(expected.read_bytes()).hexdigest()=={checksum!r}
    calls=[]
    mode={mode!r}
    def watch(frame,event,arg):
        code=frame.f_code
        if event=="call" and code.co_qualname=={symbol!r} and code.co_filename==str(expected):
            calls.append(1)
            if mode=="interrupt":
                raise Interrupted()
    assert not sys.getprofile()
    sys.setprofile(watch)
    try:
        operation()
    except Interrupted:
        assert mode=="interrupt" and len(calls)==1
    else:
        assert mode!="interrupt"
        assert bool(calls)==(mode!="distractor")
    finally:
        sys.setprofile(None)
""".encode()


def validate(name, table, i, files, wheel):
    row = table[i]
    target = path(name, row)
    proof = row["proof"]
    other = table[row["noise"] - 1]["proof"]
    signatures = {}
    for mode, body in (
        ("positive", proof),
        ("interrupt", proof),
        ("distractor", other),
        ("sequence", proof + "\n" + other),
    ):
        content = test_module(
            target.removeprefix("app/"), sha(files[target].encode()), row["symbol"], body, mode
        )
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            t = Path(tmp)
            check = boxes.single(
                "upstream",
                ["test_issue.py"],
                {
                    "/tests": boxes.assemble(t / "tests", {"test_issue.py": content}),
                    "/wheels": boxes.assemble(t / "deps", boxes.toolkit(True) | wheel),
                },
            )
        if check != {"exit": 0, "stats": {"passed": 1}}:
            print("UNVERIFIED", name, i + 1, mode, flush=True)
            need(False, "BEHAVIOUR")
        signatures[mode] = sha(content)
    return signatures


def material(test):
    inputs = load(Path("/source/issues.json"), private=True)
    exact(sorted(inputs), sorted(dict(plan.PACKAGES)))
    rows = {}
    names = {}
    for p, (name, _) in enumerate(plan.PACKAGES, 1):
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
    pins = common.attest("p24-corpus", note)
    exact(pins["version"], version())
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
        save(out / "corpus.json", common.attested("p24-corpus", data))
    record = load(out / "corpus.json", private=True)
    exact(common.attest("p24-corpus", record), data)
    exact(sorted(f.name for f in out.iterdir()), ["corpus.json", "labels", "subjects"])
    print("CORPUS", digest(record), flush=True)


if __name__ == "__main__":
    common.run(main)
