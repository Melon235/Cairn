"""Check the independent upstream distributions. Do not import them in the controller."""

import base64
import csv
import datetime
import io
import os
import ssl
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

from .core import BASE, HERE, decode, directory, exact, file, need, put, sha

LOCK = "f80f7f652b57c1a2b051262e8238714d9e0377bcd1803b3cb0f4f153bdb78f4d"
LIBRARIES = ("humanize", "jmespath", "jsonpointer", "mistune", "pathspec", "semver")
TOOLS = {
    "setuptools-82.0.0-py3-none-any.whl": "70b18734b607bd1da571d097d236cfcfacaf01de45717d59e6e04b96877532e0",
    "wheel-0.46.3-py3-none-any.whl": "4b399d56c9d9338230118d705d9737a2a468ccca63d5e813e2a4fc7815d8bc4d",
    "packaging-26.0-py3-none-any.whl": "b36f1fef9334a5588b4166f8bcd26a14e521f2b55e6b9de3aaa80d3ff7a37529",
}
TEST_TOOLS = {
    "iniconfig-2.3.0-py3-none-any.whl": "f631c04d2c48c52b84d0d0549c99ff3859c98df65b3101406327ecc7d53fbf12",
    "pluggy-1.6.0-py3-none-any.whl": "e920276dd6813095e9377c0bc5566d94c932c33b27a3e3945d8389c374dd4746",
    "pygments-2.19.2-py3-none-any.whl": "86540386c03d588bb81d44bc3928634ff26449851e99741617ecb9037ee5ec0b",
    "pytest-8.4.2-py3-none-any.whl": "872f880de3fc3a5bdc88a11b39c9710c3497a547cfa9320bc3c5e62fbf272e79",
}
UPSTREAM = {
    "humanize": ["tests/test_filesize.py", "tests/test_lists.py", "tests/test_number.py"],
    "jmespath": ["tests/test_parser.py"],
    "jsonpointer": ["tests.py"],
    "mistune": ["tests/test_commonmark.py"],
    "pathspec": ["tests/test_02_gitwildmatch.py", "tests/test_03_pathspec.py"],
    "semver": ["tests/test_compare.py", "tests/test_bump.py", "tests/test_match.py"],
}


def catalogue():
    source = file(HERE / "libraries.json")
    need(sha(source) == LOCK, "LIBRARY_LOCK")
    info = decode(source)
    exact(list(info), list(LIBRARIES))
    for dep in info.values():
        for k in ("sdist", "bdist_wheel"):
            spec = dep[k]
            date = datetime.datetime.fromisoformat(spec["time"])
            need(date < datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC))
            need(spec["url"].startswith("https://files.pythonhosted.org/packages/"))
            need(spec["file"] == spec["url"].split("/")[-1] and spec["bytes"] <= 4_000_000)
    return info


def record(archive, metadata):
    members = archive.infolist()
    names = {z.filename for z in members}
    need(len(members) == len(names) and 0 < len(names) < 1000, "WHEEL_MEMBERS")
    for z in members:
        p = Path(z.filename)
        need(
            str(p) == z.filename
            and not p.is_absolute()
            and ".." not in p.parts
            and "\\" not in z.filename
            and z.file_size < 4_000_000
            and (z.external_attr >> 28) in (0, 8),
            "WHEEL_PATH",
        )
    path = metadata + "/RECORD"
    entries = list(csv.reader(io.StringIO(archive.read(path).decode()), strict=True))
    need(len(entries) == len(names) and names == {a for a, b, c in entries}, "WHEEL_RECORD")
    for name, checksum, size in entries:
        if name == path:
            need(not checksum and not size)
            continue
        data = archive.read(name)
        value = base64.urlsafe_b64encode(bytes.fromhex(sha(data))).rstrip(b"=").decode()
        need(size == str(len(data)) and checksum == "sha256=" + value, "WHEEL_DIGEST")
    return names


def contents(folder, pkg):
    info = catalogue()[pkg]

    def material(key):
        spec = info[key]
        body = file(folder / spec["file"], limit=spec["bytes"])
        need(len(body) == spec["bytes"] and sha(body) == spec["sha256"], "LIBRARY_DIGEST")
        return body

    sources = {}
    prefix = pkg + "-" + info["version"] + "/"
    with tarfile.open(fileobj=io.BytesIO(material("sdist")), mode="r:gz") as archive:
        total = 0
        for member in archive:
            if member.isdir():
                continue
            name = member.name.removeprefix(prefix)
            total += member.size
            need(
                name != member.name
                and Path(name).as_posix() == name
                and "\\" not in name
                and not Path(name).is_absolute()
                and ".." not in Path(name).parts
                and member.isfile()
                and total <= 32_000_000
                and name not in sources,
                "SOURCE_MEMBER",
            )
            sources[name] = archive.extractfile(member).read()
    need(
        sha(sources[info["license_file"].removeprefix(prefix)]) == info["license_sha256"],
        "LICENSE",
    )
    wheel = material("bdist_wheel")
    count = 0
    with zipfile.ZipFile(io.BytesIO(wheel)) as archive:
        names = record(archive, prefix[:-1] + ".dist-info")
        for name in sorted(names):
            if name.endswith(".py"):
                value = archive.read(name)
                src = sources.get(name, sources.get("src/" + name))
                if name == "jmespath-1.0.1.data/scripts/jp.py":
                    src = sources["bin/jp.py"].replace(
                        b"#!/usr/bin/env python\n", b"#!python\n", 1
                    )
                need(src == value, "UPSTREAM_CODE")
                count += 1
    tests = {k: v for k, v in sources.items() if k.startswith("tests/") or k == "tests.py"}
    need(set(UPSTREAM[pkg]) <= tests.keys() and count > 0)
    return {info["bdist_wheel"]["file"]: wheel}, tests, count


class Fixed(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Redirect denied")


def fetch(root):
    directory(root)
    opener = urllib.request.build_opener(
        Fixed(),
        urllib.request.HTTPSHandler(
            context=ssl.create_default_context(cafile="/etc/ssl/certs/ca-certificates.crt")
        ),
    )
    for name, item in catalogue().items():
        for key in ("sdist", "bdist_wheel"):
            data = item[key]
            dest = root / data["file"]
            if not dest.exists():
                with opener.open(data["url"], timeout=45) as r:
                    body = r.read(data["bytes"] + 1)
                    need(r.status == 200 and r.url == data["url"])
                need(len(body) == data["bytes"] and sha(body) == data["sha256"])
                put(dest, body)
        contents(root, name)


if __name__ == "__main__":
    os.umask(0o077)
    need(sys.argv[1:] == ["fetch"] and "GITHUB_ACTIONS" not in os.environ)
    fetch(BASE / "A/inputs")
    print("VERIFIED 6 LIBRARIES")
