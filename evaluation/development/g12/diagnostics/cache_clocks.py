"""Unscored diagnostic. Reconcile two existing cache tests against a TTL contract.

The original and both controlled variants use the same actions and assertions.
Only the time of the second cache is varied on temporary copies, never in a delivery.
"""

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
from material import CASES, screen, sha, sources  # noqa: E402
from paired_inputs import pair  # noqa: E402

PATH = "tests/stage10/test_ar4_commit.py"
METHODS = [
    "test_dependency_error_without_execution_detail_is_unknown",
    "test_programming_error_propagates_from_commit",
]


def inspect(a):
    case = dict(CASES["H04"], selectors={PATH: METHODS})
    base = screen.git(a.repo, "show", case["start"] + ":" + PATH)
    token = b"clock=lambda: datetime.now(UTC)"
    assert base.count(token) == 2
    imports = b"from cache_support import NOW\nfrom datetime import timedelta\n"

    def edit(delta):
        data = base.replace(b"import pytest\n", b"import pytest\n" + imports)
        return data.replace(
            token, b"clock=lambda: NOW + timedelta(seconds=" + str(delta).encode() + b")"
        )

    versions = {"start": {}, "reference": sources(a.repo, "H04")}
    for slot, (_, _, overlay) in pair(a.evidence, "H04", case["start"]).items():
        versions[slot] = overlay
    for key, overlay in versions.items():
        for label, tests in (("original", base), ("same_time", edit(0)), ("expired", edit(61))):
            ident = key + "_" + label
            work = dict(case, id="H04")
            if not overlay:
                work[ident] = case["start"]
            r = screen.probe(a, work, ident, {PATH: tests}, overlay)
            xml = a.out / ("H04-" + ident + ".xml")
            r.update(
                source={k: sha(v) for k, v in overlay.items()},
                fixture=sha(tests),
                xml_sha256=sha(xml.read_bytes()) if xml.exists() else None,
            )
            with (a.out / ("H04-" + ident + ".json")).open("x") as h:
                json.dump(r, h, indent=2, sort_keys=True)
                h.write("\n")
            assert set(r["outcomes"]) == {
                PATH[:-3].replace("/", ".") + "::" + method for method in METHODS
            }
            print(ident, r["exit"], list(r["outcomes"].values()), flush=True)
            if key == "start" or label == "same_time" and key == "reference":
                assert r["exit"] == 0 and set(r["outcomes"].values()) == {"passed"}
            if key == "reference" and label == "expired":
                assert r["exit"] == 1 and set(r["outcomes"].values()) == {"failure"}


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    for k in ["repo", "evidence", "out", "python"]:
        p.add_argument("--" + k, type=Path, required=True)
    cfg = p.parse_args()
    cfg.out = cfg.out.resolve()
    cfg.out.mkdir()
    cfg.python = cfg.python.absolute()
    cfg.repo = cfg.repo.resolve()
    cfg.evidence = cfg.evidence.resolve()
    inspect(cfg)
