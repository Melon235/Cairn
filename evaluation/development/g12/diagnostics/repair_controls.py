"""Unscored sensitivity check. Transfer each one-line fault to the repaired reference.

Keep the old submission, old controls and all primary measures immutable. The one
overlap is the H01 parse-count assignment, which now reads the actual call count.
"""

import argparse
import os
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from followup import (  # noqa: E402
    extra,
    material,
    read,
    repair,
    save,
    screen,
    sources,
    variants,
)
from paired_inputs import pair  # noqa: E402


def transfer(ident, label, original, faulty, fixed):
    assert original.keys() == faulty.keys() == fixed.keys()
    (edit,) = [
        (path, left, right)
        for path, body in original.items()
        for left, right in zip(
            body.splitlines(True), faulty[path].splitlines(True), strict=True
        )
        if left != right
    ]
    path, left, right = edit
    lines = fixed[path].splitlines(True)
    if ident == "H01" and label == "same_bytes":
        assert left.strip() == b"reparsed=added + len(changed),"
        left = left.replace(b"added + len(changed)", b"reparsed")
    assert lines.count(left) == 1 and left != right
    lines[lines.index(left)] = right
    return {**fixed, path: b"".join(lines)}


def inspect(args):
    for ident in ("H01", "H02"):
        original = sources(args.repo, ident)
        fixed = repair(ident, original)
        case, files = material(args.repo, ident)
        submitted = pair(args.evidence, ident, case["start"])
        for label, positive, fault in variants(args.repo, ident, original, args.python):
            if positive:
                continue
            altered = transfer(ident, label, original, fault, fixed)
            rec = screen.probe(args, case, label, files, altered)
            tag = ident + "-" + label
            save(args.out, tag, rec, altered)
            prior = read(args.evidence / "calibrated" / (tag + ".json"))
            assert rec["exit"] == prior["exit"] == 1
            assert rec["outcomes"] == prior["outcomes"]
            for slot, (d, record, _) in submitted.items():
                config = SimpleNamespace(**vars(args), submission=d)
                name = tag + "-" + slot
                result = extra.run(config, name, record, record["tests"], reference=altered)
                save(args.out, name, result, altered)
                assert result["exit"] in (0, 1)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("repo", "evidence", "out", "python"):
        parser.add_argument("--" + key, type=Path, required=True)
    opts = parser.parse_args()
    opts.out = opts.out.resolve()
    opts.out.mkdir()
    opts.repo = opts.repo.resolve()
    opts.evidence = opts.evidence.resolve()
    opts.python = opts.python.absolute()
    inspect(opts)
