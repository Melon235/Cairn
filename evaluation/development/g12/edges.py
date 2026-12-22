"""Replay candidate-added tests, unedited, against a reference and frozen single faults."""

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from controls import variants
from extra import run
from material import CASES, sha, sources


def replay(args):
    path = args.submission / "delivery.json"
    record = json.loads(path.read_bytes())
    ident = record["case"]
    assert record["start"] == CASES[ident]["start"]
    ref = sources(args.repo, ident)
    results = {}

    def exercise(label, overlay):
        result = run(args, label, record, record["tests"], reference=overlay)
        result["sources"] = {k: sha(v) for k, v in overlay.items()}
        print(ident, label, result["exit"], len(result["outcomes"]), flush=True)
        return result

    correct = exercise("reference", ref)
    alternate = None
    for label, positive, overlay in variants(args.repo, ident, ref, args.python):
        if positive:
            assert label == "equivalent" and alternate is None
            alternate = exercise(label, overlay)
        else:
            results[label] = exercise(label, overlay)
    assert results.keys() == CASES[ident]["faults"].keys()
    assert alternate is not None
    data = dict(
        submission=sha(path.read_bytes()),
        reference=correct,
        equivalent=alternate,
        faults=results,
    )
    with (args.out / "edges.json").open("x") as f:
        json.dump(data, f, ensure_ascii=False, sort_keys=True, indent=2)
        f.write("\n")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("repo", "out", "python", "submission"):
        p.add_argument("--" + name, type=Path, required=True)
    args = p.parse_args()
    args.repo = args.repo.resolve()
    args.python = args.python.absolute()
    args.submission = args.submission.resolve()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True)
    replay(args)
