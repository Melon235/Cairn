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

from . import materials, remaining, sample

ROOT = materials.ROOT.parent / "G"
PIN = Path(__file__).parent / "new_archives.json"


def locks(cohort=sample):
    need(cohort in (sample, remaining))
    pin = PIN if cohort is sample else PIN.with_name("remaining_archives.json")
    exact(acquire.checksum(pin), cohort.LOCKS)
    return load(pin)


def prepare():
    need(
        __debug__
        and len(sys.argv) == 2
        and sys.argv[1] in ("fetch", "verify", "remaining-fetch", "remaining-verify")
    )
    need(
        not {"GITHUB_ACTIONS", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "CAIRN_DSN"}
        & os.environ.keys()
    )
    extra = sys.argv[1].startswith("remaining-")
    cohort = remaining if extra else sample
    rows = cohort.locked(acquire.BASE)
    known = locks(cohort)
    root = ROOT.parent / "M" / "G" if extra else ROOT
    directory(root)
    creating = sys.argv[1] in ("fetch", "remaining-fetch")
    if creating:
        for name in ("archives", "inputs"):
            acquire.private(root / name)
    inputs = []
    total = 0
    for i, case in enumerate(rows, 1):
        rev = case["base"]
        project = case["project"]
        archive = root / "archives" / (rev + ".tar.gz")
        if creating and not archive.exists():
            body = materials.get(project, rev)
            exact(sha(body), known[rev])
            put(archive, body)
        exact(acquire.checksum(archive), known[rev])
        files = materials.tree(archive, project, rev, case.get("group"))
        record = dict(
            ordinal=i, project=project, task=case["text"], tree=packet.inventory(files)
        )
        dest = root / "inputs" / f"{i:02d}"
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
        sorted(p.name for p in (root / "archives").iterdir()),
        sorted(k + ".tar.gz" for k in known),
    )
    exact(
        sorted(p.name for p in (root / "inputs").iterdir()),
        [f"{i:02d}" for i in range(1, cohort.COUNT + 1)],
    )
    exact([len(inputs), total, digest(inputs)], [cohort.COUNT, cohort.FILES, cohort.INPUTS])
    print("REMAINING" if extra else "DISJOINT", len(inputs), total, flush=True)


if __name__ == "__main__":
    isolated_main(prepare)
