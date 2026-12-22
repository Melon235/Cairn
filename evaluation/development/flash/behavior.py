"""E08. Replay public, fixed inputs on two approved source trees in the isolated runner."""

import json
import time
from itertools import groupby
from pathlib import Path

from cairn.claim_fixtures import fixture
from cairn.claims import FixtureBatch
from cairn.code import read_blobs
from cairn.git import git
from cairn.probes import isolated, sandbox
from cairn.safety import digest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
REVISIONS = (
    "192e91cdb7bec7c55f56ddb64d0dca3d823dacdb",
    "32ed7f12a2f3f55517a27c6324b8b0cbbdb9f66a",
)


def historical_files(rev):
    assert rev in REVISIONS
    entries = {}
    for row in git(REPO, "ls-tree", "-rlz", rev, "--", "src/cairn").split(b"\0"):
        if row.endswith(b".py"):
            meta, name = row.split(b"\t")
            mode, kind, blob, size = meta.split()
            assert (mode, kind) == (b"100644", b"blob")
            entries[name.decode()] = (blob.decode(), int(size))
    return dict(read_blobs(REPO, entries))


def run():
    rows = json.loads((HERE / "acceptance.json").read_bytes())["cases"]
    output = []
    for rev, group in groupby(rows, key=lambda r: r["rev"]):
        block = list(group)
        ids = ["_".join(f"{k}-{n}" for k, n in row["counts"].items()) for row in block]
        cases = {key: fixture(key) for key in ids}
        assert len(cases) == 12
        for key, row in zip(ids, block, strict=True):
            assert digest(cases[key]) == row["input_hash"] and row["schema_valid"]
        job = {"adapter": "request_fixture", "cases": cases}
        sources = historical_files(rev)
        batch = isolated(sandbox(REPO), sources, job, time.monotonic() + 3)
        assert isinstance(batch, FixtureBatch)
        observed = {c.id: c for c in batch.cases}
        assert set(observed) == set(cases)
        for key, row in zip(ids, block, strict=True):
            res = observed[key]
            assert res.accepted == row["observed"]["accept"]
            if not res.accepted:
                assert list(res.error_location) == row["observed"]["reasons"][0]["loc"]
            output.append(dict(rev=rev, input_hash=row["input_hash"], **res.model_dump()))
    assert len(output) == 24 and sum(not r["accepted"] for r in output) == 4
    return output


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
