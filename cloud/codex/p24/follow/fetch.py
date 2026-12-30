"""Acquire only the registered immutable PyPI releases. Do not execute package code."""

import os
import ssl
import sys
import urllib.request
from pathlib import Path

from cloud.codex.p21 import libraries
from cloud.codex.p21.core import (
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

from ..fetch import release
from . import design, lock

BASE = Path("/workspace/cairn-progress/P24/C/revision")
INPUTS = BASE / "inputs"
CAP = 6 * 1024 * 1024


def main():
    need("GITHUB_ACTIONS" not in os.environ)
    (name,) = sys.argv[1:]
    lock.verify()
    version = dict(design.CANDIDATES + design.ALTERNATES)[name]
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
