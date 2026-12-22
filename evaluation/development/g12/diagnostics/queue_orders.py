"""Check an extra release-order witness. These measurements do not feed the score."""

import argparse
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from followup import save, screen, sha, sources, variants  # noqa: E402
from material import CASES  # noqa: E402
from paired_inputs import pair  # noqa: E402


def inspect(a):
    path = "tests/test_after_freeze_x03.py"
    q = dict(
        CASES["X03"],
        selectors={path: ["test_event_boundary", "test_whole_prefix_without_another_release"]},
    )
    tests = (HERE / "X03/witness.py").read_bytes()
    versions = {"reference": sources(a.repo, "X03")}
    (versions["equivalent"],) = (
        overlay
        for _, equal, overlay in variants(a.repo, "X03", versions["reference"], a.python)
        if equal
    )
    for slot, (_, _, overlay) in pair(a.evidence, "X03", q["start"]).items():
        versions[slot] = overlay

    for tag, overlay in versions.items():
        rec = screen.probe(a, q, tag, {path: tests}, overlay)
        label = "X03-" + tag
        rec["fixture"] = sha(tests)
        save(a.out, label, rec, overlay)
        assert rec["exit"] == 0 and len(rec["outcomes"]) == 10
        assert set(rec["outcomes"].values()) == {"passed"}
        for t in ET.parse(a.out / (label + ".xml")).iter("testcase"):
            if t.get("name") == "test_whole_prefix_without_another_release":
                print(tag, {p.get("name"): p.get("value") for p in t.iter("property")})
            if "[returned-" in t.get("name"):
                row = {p.get("name"): p.get("value") for p in t.iter("property")}
                print(tag, t.get("name"), row["order"], row["active_units"])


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
