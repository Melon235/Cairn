"""Verify or prepare a disjoint source cache. Only immutable public archives are fetched."""

import os
import sys
from pathlib import Path

from cloud.codex.p20.blind import acquire, packet
from cloud.codex.p21.core import (
    digest,
    directory,
    exact,
    isolated_main,
    load,
    need,
    put,
    save,
    sha,
)

from . import materials, sample

ROOT = materials.ROOT.parent / "G"
PIN = Path(__file__).parent / "new_archives.json"


def locks():
    exact(acquire.checksum(PIN), sample.LOCKS)
    return load(PIN)


def prepare():
    need(__debug__ and len(sys.argv) == 2 and sys.argv[1] in ("fetch", "verify"))
    need(
        not {"GITHUB_ACTIONS", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "CAIRN_DSN"}
        & os.environ.keys()
    )
    rows = sample.locked(acquire.BASE)
    known = locks()
    directory(ROOT)
    creating = sys.argv[1] == "fetch"
    if creating:
        for name in ("archives", "inputs"):
            acquire.private(ROOT / name)
    inputs = []
    total = 0
    for i, case in enumerate(rows, 1):
        rev = case["base"]
        project = case["project"]
        archive = ROOT / "archives" / (rev + ".tar.gz")
        if creating and not archive.exists():
            body = materials.get(project, rev)
            exact(sha(body), known[rev])
            put(archive, body)
        exact(acquire.checksum(archive), known[rev])
        files = materials.tree(archive, project, rev, case.get("group"))
        record = dict(
            ordinal=i, project=project, task=case["text"], tree=packet.inventory(files)
        )
        dest = ROOT / "inputs" / f"{i:02d}"
        if creating and not dest.exists():
            dest.mkdir(mode=0o700)
            for key, data in files.items():
                p = dest / "code" / packet.relative(key)
                p.parent.mkdir(parents=True, exist_ok=True)
                put(p, data)
            save(dest / "request.json", record)
        materials.check(dest, record, files)
        inputs.append(record)
        total += len(files)
    exact(sorted(known), sorted(r["base"] for r in rows))
    exact(
        sorted(p.name for p in (ROOT / "archives").iterdir()),
        sorted(k + ".tar.gz" for k in known),
    )
    exact(
        sorted(p.name for p in (ROOT / "inputs").iterdir()),
        [f"{i:02d}" for i in range(1, sample.COUNT + 1)],
    )
    exact([len(inputs), total, digest(inputs)], [sample.COUNT, sample.FILES, sample.INPUTS])
    print("DISJOINT", len(inputs), total, flush=True)


if __name__ == "__main__":
    isolated_main(prepare)
