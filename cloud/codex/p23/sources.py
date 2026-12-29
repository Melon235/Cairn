"""The only external reads are optional preparation of these exact public archives."""

import io
import os
import re
import ssl
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from cairn.safety import scan
from cloud.codex.p21 import boxes, libraries
from cloud.codex.p21.core import decode, directory, disconnected, exact, file, need, put, sha

from . import common, plan

LOCK = "e391f31f4cb76b234f2f9fe615333e8ce6e9a46b59974acc75976bf74ba215c3"
VENDOR = Path("/inputs")
TESTS = {
    "cachetools": [
        "tests/test_cache.py",
        "tests/test_fifo.py",
        "tests/test_lru.py",
        "tests/test_keys.py",
    ],
    "tinydb": [
        "tests/test_operations.py",
        "tests/test_queries.py",
        "tests/test_tables.py",
        "tests/test_utils.py",
    ],
    "more-itertools": ["tests/test_recipes.py", "tests/test_more.py"],
    "toolz": [
        "tests/test_dicttoolz.py",
        "tests/test_itertoolz.py",
        "tests/test_recipes.py",
        "tests/test_utils.py",
    ],
    "boltons": [
        "tests/test_iterutils.py",
        "tests/test_listutils.py",
        "tests/test_dictutils.py",
    ],
    "tomlkit": ["tests/test_utils.py", "tests/test_api.py", "tests/test_build.py"],
}
# Only this reviewable subset is needed for the first calibration exercise.
BOLTONS = {"__init__", "iterutils", "typeutils", "dictutils", "listutils", "namedutils"}


def catalogue():
    data = file(common.HERE / "public.json")
    exact(sha(data), LOCK, "PUBLIC_LOCK")
    info = decode(data)
    pulse = info["beacon"]
    exact(pulse["round"], plan.ROUND)
    exact(pulse["randomness"], sha(bytes.fromhex(pulse["signature"])))
    exact({k: r["version"] for k, r in info["upstream"].items()}, plan.PROJECTS | plan.PRACTICE)
    return info


def roster():
    return plan.assignment(catalogue()["beacon"]["randomness"]) + list(plan.PRACTICE)


def ingredient(k):
    need(type(k) is int and 1 <= k <= 6)
    return roster()[k - 1]


def fetch():
    folder = common.BASE / "A/inputs"
    directory(folder)
    client = urllib.request.build_opener(
        libraries.Fixed(),
        urllib.request.HTTPSHandler(
            context=ssl.create_default_context(cafile="/etc/ssl/certs/ca-certificates.crt")
        ),
    )
    for k, item in catalogue()["upstream"].items():
        for kind in ("sdist", "bdist_wheel"):
            spec = item[kind]
            name = spec["file"]
            url = spec["url"]
            size = spec["bytes"]
            need(
                re.fullmatch(r"[a-zA-Z0-9_.+-]+", name)
                and url.startswith("https://files.pythonhosted.org/packages/")
                and url.split("/")[-1] == name
                and 1 <= size < 4000000
            )
            dst = folder / name
            if not dst.exists():
                with client.open(url, timeout=45) as r:
                    b = r.read(size + 1)
                    need(
                        r.url == url
                        and r.status == 200
                        and len(b) == size
                        and sha(b) == spec["sha256"]
                    )
                put(dst, b)
        check(k, folder)
    print("LOCKED_RELEASES", len(roster()), flush=True)


def members(blob, root):
    src = {}
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as arc:
        total = 0
        for m in arc:
            if m.isdir():
                continue
            rel = m.name.removeprefix(root + "/")
            path = Path(rel)
            total += m.size
            need(
                rel != m.name
                and path.as_posix() == rel
                and ".." not in path.parts
                and not path.is_absolute()
                and "\\" not in rel
                and m.isfile()
                and total < 32000000
                and len(src) < 4096
                and rel not in src,
                "SDIST",
            )
            src[rel] = arc.extractfile(m).read()
    return src


def check(pkg, folder=VENDOR):
    d = catalogue()["upstream"][pkg]

    def blob(kind):
        spec = d[kind]
        value = file(folder / spec["file"], limit=spec["bytes"])
        exact([len(value), sha(value)], [spec["bytes"], spec["sha256"]])
        return value

    whl = blob("bdist_wheel")
    src = members(blob("sdist"), d["root"])
    exact(sha(src[d["license_file"]]), d["license_sha256"])
    files = {}
    count = 0
    with zipfile.ZipFile(io.BytesIO(whl)) as arc:
        (meta,) = [p.split("/")[0] for p in arc.namelist() if p.endswith(".dist-info/RECORD")]
        exact(meta, pkg.replace("-", "_") + "-" + d["version"] + ".dist-info")
        for p in sorted(libraries.record(arc, meta)):
            if not p.endswith(".py") or "tests" in Path(p).parts:
                continue
            value = arc.read(p)
            need(src.get(p, src.get("src/" + p)) == value, "SDIST_MISMATCH")
            count += 1
            if pkg == "boltons" and Path(p).stem not in BOLTONS:
                continue
            scan(value)
            files[p] = value
    need(len(files) > 0)
    files["LICENSE"] = src[d["license_file"]]
    tests = {
        p.removeprefix("toolz/"): body
        for p, body in src.items()
        if p.startswith("tests/") or p.startswith("toolz/tests/")
    }
    need(set(TESTS[pkg]) <= tests.keys())
    return {d["bdist_wheel"]["file"]: whl}, tests, files, count


def qualify():
    disconnected()
    stats = {}
    for name in roster():
        wheel, tests, app, count = check(name)
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            t = Path(tmp)
            mounts = {
                "/tests": boxes.assemble(t / "tests", tests),
                "/wheels": boxes.assemble(t / "wheels", boxes.toolkit(True) | wheel),
            }
            r = boxes.single("upstream", TESTS[name], mounts)
            print("SUITE", name, count, len(app) - 1, r["exit"], r["stats"], flush=True)
            exact(r["exit"], 0, "SUITE")
            passed = r["stats"]["passed"]
            need(passed > 0)
            expected = {"passed": passed}
            if name == "more-itertools":
                # Vendor's mutually exclusive zip(strict=True) branches. Check
                # both node IDs alone so a different skipped test cannot pass.
                base = "tests/test_recipes.py::TransposeTests::test_incompatible_"
                for case, outcome in (("allow", "skipped"), ("error", "passed")):
                    item = boxes.single("upstream", [base + case], mounts)
                    exact([item["exit"], item["stats"]], [0, {outcome: 1}], "NODE")
                expected = {"passed": 669, "skipped": 1}
            exact(r["stats"], expected, "SUITE")
            stats[name] = dict(
                total=count,
                in_scope=len(app) - 1,
                passed=passed,
                skipped=expected.get("skipped", 0),
            )
    return stats


if __name__ == "__main__":

    def main():
        need("GITHUB_ACTIONS" not in os.environ)
        if sys.argv[1:] == ["fetch"]:
            fetch()
        else:
            exact(sys.argv[1:], ["upstream"])
            print("CLEAN", sum(row["passed"] for row in qualify().values()))

    common.run(main)
