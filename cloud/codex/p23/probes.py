"""Qualify eight unrelated report triplets and eight two-commit histories before observation."""

import ast
import io
import sys
import tempfile
import zipfile
from pathlib import Path

from cairn.safety import scan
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

from . import common, custody, sources

PACKAGES = "111330acced2b611b462af02d42c63951708cfa08b7036a97365c2f7da6bb0a5"
KINDS = ("long", "adjacent")
TYPES = ("plain", "example", "noise")
HISTORY = ("continue", "correct", "revoke", "switch", "missing", "exact", "basename")
CONDITIONS = ("prior", "fresh")
ORIGIN = Path("/source")
IN = Path("/inputs")


def archived():
    path = common.HERE / "examples.json"
    exact(sha(file(path)), PACKAGES)
    result = {}
    for name, spec in load(path).items():

        def read(key, spec=spec):
            obj = spec[key]
            value = file(IN / obj["file"], private=True)
            exact([len(value), sha(value)], [obj["bytes"], obj["sha256"]])
            return value

        wheel = read("bdist_wheel")
        src = sources.members(read("sdist"), spec["root"])
        exact(sha(src[spec["license_file"]]), spec["license_sha256"])
        code = {}
        with zipfile.ZipFile(io.BytesIO(wheel)) as blob:
            files = libraries.record(blob, f"{name}-{spec['version']}.dist-info")
            for p in sorted(files):
                if p.endswith(".py"):
                    body = blob.read(p)
                    need(body == src.get("src/" + p, src.get(p)) and p.startswith(name + "/"))
                    scan(body)
                    code[p[len(name) + 1 :]] = body.decode()
        result[name] = (code, {spec["bdist_wheel"]["file"]: wheel})
    exact({n: len(code) for n, (code, _) in result.items()}, {"click": 16, "packaging": 14})
    return result


def triplet(row, archive):
    name = row["package"]
    code, wheel = archive[name]
    is_short = row["scope"] == "scope"
    path = "app/" + name + "/"
    need(row["scope"] in ("scope", "whole") and len(set(row["modules"])) == 3)
    files = {path + k: v for k, v in code.items() if not is_short or k in row["modules"]}
    target = path + row["target"]
    decoy = path + row["decoy"]
    need(target in files and decoy in files and target != decoy)
    need(
        row["symbol"]
        in {n.name for n in ast.parse(files[target]).body if isinstance(n, ast.FunctionDef)}
    )
    need(row["symbol"] not in row["body"] and len(row["body"].encode()) >= 900)
    prompt = row["body"]
    sample = (
        prompt
        + "\n\nReproducer\n"
        + "\x60" * 3
        + "python\n"
        + row["example"]
        + "\n"
        + "\x60" * 3
    )
    noise = (
        sample
        + "\n\nUnrelated check from the same shell session\n"
        + "\x60" * 3
        + "python\n"
        + row["noise"]
        + "\n"
        + "\x60" * 3
    )
    for text in (prompt, sample, noise):
        scan(text.encode())
    tools = boxes.toolkit(True)
    if name == "packaging":
        # Keep the tested artifact as the only distribution with this name.
        # Both archives were already hash checked. Pytest 8.4 accepts 24.1.
        tools.pop("packaging-26.0-py3-none-any.whl")
    # Each snippet in isolation plus their actual order as a pair.
    for i, body in enumerate(
        (row["example"], row["noise"], row["example"] + "\n" + row["noise"])
    ):
        wrapped = "def test_operator():\n" + "".join(
            "    " + s + "\n" for s in body.splitlines()
        )
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            t = Path(tmp)
            check = boxes.single(
                "upstream",
                ["test_it.py"],
                {
                    "/wheels": boxes.assemble(t / "deps", tools | wheel),
                    "/tests": boxes.assemble(t / "tests", {"test_it.py": wrapped.encode()}),
                },
            )
        exact(check, {"exit": 0, "stats": {"passed": 1}}, f"EXAMPLE_{i}")
    return dict(files=files, texts=[prompt, sample, noise]), dict(
        target=target, distractor=decoy, scope=row["scope"]
    )


def history(row):
    primary, other = row["primary"], row["alternate"]
    need(Path(primary).name == Path(other).name and primary != other)
    need(set(row["delta"]) == {primary} and {primary, other} <= row["seed"].keys())
    for p, v in (row["seed"] | row["delta"]).items():
        need(p.startswith("app/") and ".." not in Path(p).parts)
        scan(v.encode())
        ast.parse(v)
    exact(len(row["questions"]), len(HISTORY))
    need(row["delta"][primary] != row["seed"][primary])
    for question in row["questions"]:
        scan(question.encode())
    return dict(
        seed=row["seed"], change=row["delta"], prior=row["prior"], texts=row["questions"]
    ), dict(primary=primary, alternate=other)


def version():
    return common.fingerprint(["probes.py", "examples.json", "sources.py", "common.py"])


def seal():
    directory(common.OUT)
    need(not list(common.OUT.iterdir()))
    for role in ("subjects", "labels"):
        (common.OUT / role).mkdir(mode=0o700)
    archive = archived()
    result = {}
    targets = set()
    for kind in KINDS:
        items = load(ORIGIN / kind, private=True)
        exact([r["id"] for r in items], list(range(1, 9)))
        for i, row in enumerate(items, 1):
            key = f"{kind}-{i}"
            print("PROBE", kind, i, flush=True)
            subject, label = triplet(row, archive) if kind == "long" else history(row)
            if kind == "long":
                need(label["target"] not in targets)
                targets.add(label["target"])
            save(common.OUT / "subjects" / key, subject)
            save(common.OUT / "labels" / key, label)
            result[key] = dict(
                subjects=digest(subject),
                labels=digest(label),
                texts=[custody.messages({"request": s}) for s in subject["texts"]],
            )
        if kind == "long":
            for package in archive:
                exact(
                    sorted(r["scope"] for r in items if r["package"] == package),
                    ["scope"] * 2 + ["whole"] * 2,
                )
    note = common.attested("probes", dict(version=version(), rows=result))
    save(common.OUT / "probes.json", note)
    print("PROBES", digest(note), flush=True)


def pinned():
    from .anchor import PROBES

    path = common.HERE / "probes.json"
    exact(sha(file(path)), PROBES)
    data = common.attest("probes", load(path))
    exact(data["version"], version())
    exact(sorted(data["rows"]), sorted(f"{kind}-{i}" for kind in KINDS for i in range(1, 9)))
    return data["rows"]


def obtain(records, kind, n, *, label=False):
    need(kind in KINDS and type(n) is int and 1 <= n <= 8)
    key = f"{kind}-{n}"
    role = "labels" if label else "subjects"
    value = load(Path("/" + role) / key, private=True)
    exact(digest(value), records[key][role])
    if not label:
        exact([custody.messages({"request": s}) for s in value["texts"]], records[key]["texts"])
    return value


def main():
    disconnected()
    exact(sys.argv[1:], ["probes"])
    seal()


if __name__ == "__main__":
    common.run(main)
