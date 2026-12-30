"""Acquire only the registered immutable PyPI releases. Do not execute package code."""

import os
import re
import ssl
import sys
import urllib.request
from pathlib import Path

from cloud.codex.p21 import libraries
from cloud.codex.p21.core import (
    HASH,
    decode,
    directory,
    exact,
    file,
    load,
    need,
    put,
    save,
    sha,
)
from cloud.codex.p23 import common

from . import plan

BASE = Path("/workspace/cairn-progress/P24/B")
INPUTS = BASE / "inputs"
CAP = 6 * 1024 * 1024


def release(info, name, version):
    exact([info["info"]["name"].lower(), info["info"]["version"]], [name, version])
    result = dict(version=version, root=name + "-" + version)
    for kind, suffix in (("sdist", ".tar.gz"), ("bdist_wheel", "none-any.whl")):
        (item,) = [
            r
            for r in info["urls"]
            if r["packagetype"] == kind and r["filename"].endswith(suffix) and not r["yanked"]
        ]
        filename = item["filename"]
        need(re.fullmatch(re.escape(result["root"]) + r"[a-zA-Z0-9_.+-]*", filename))
        need(
            re.fullmatch(
                r"https://files\.pythonhosted\.org/packages/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{60}/"
                + re.escape(filename),
                item["url"],
            )
        )
        size = item["size"]
        checksum = item["digests"]["sha256"]
        need(type(size) is int and 0 < size <= CAP and HASH.fullmatch(checksum))
        result[kind] = dict(
            file=filename,
            bytes=size,
            sha256=checksum,
            url=item["url"],
            time=item["upload_time_iso_8601"],
        )
    return result


def main():
    need("GITHUB_ACTIONS" not in os.environ)
    (name,) = sys.argv[1:]
    version = dict(plan.PACKAGES + plan.RESERVES)[name]
    directory(INPUTS)
    client = urllib.request.build_opener(
        libraries.Fixed(),
        urllib.request.HTTPSHandler(
            context=ssl.create_default_context(cafile="/etc/ssl/certs/ca-certificates.crt")
        ),
    )

    def get(url, size):
        with client.open(url, timeout=45) as response:
            need(response.url == url and response.status == 200)
            body = response.read(size + 1)
            need(0 < len(body) <= size)
            return body

    index = INPUTS / (name + ".json")
    spec = release(
        decode(get("https://pypi.org/pypi/" + name + "/" + version + "/json", 1024 * 1024)),
        name,
        version,
    )
    if not index.exists():
        save(index, spec)
    exact(load(index, private=True), spec)
    for kind in ("sdist", "bdist_wheel"):
        item = spec[kind]
        path = INPUTS / item["file"]
        if not path.exists():
            body = get(item["url"], item["bytes"])
            exact([len(body), sha(body)], [item["bytes"], item["sha256"]])
            put(path, body)
        exact(sha(file(path, private=True)), item["sha256"])
    print("VERIFIED", name, version, flush=True)


if __name__ == "__main__":
    common.run(main)
