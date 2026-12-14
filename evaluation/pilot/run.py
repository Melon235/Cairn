"""Live, validated replay, or verification of published observations."""

import argparse
import os
import tempfile
from pathlib import Path

from cairn.safety import atomic_write, private_dir

from .collect import collect
from .replay import run
from .workload import ROOT


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--recorded",
        action="store_true",
        help="recompute public scores without database or GPU",
    )
    mode.add_argument(
        "--cache", type=Path, help="replay an entire completed chronological collection"
    )
    parser.add_argument("--out", type=Path, help="new local run directory")
    parser.add_argument(
        "--verify-origins",
        action="store_true",
        help="check every public source hash against local Git",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run with assertions enabled.")
    if args.recorded:
        from .score import recorded, summarize, verify_origins

        if args.out:
            parser.error("A recorded check never writes output.")
        data = recorded(ROOT / "results")
        if args.verify_origins:
            verify_origins(Path(os.environ["CAIRN_ATLAS_ROOT"]).resolve(), data)
        print("Recorded observations verified. GPU and service were not run.")
    else:
        if not os.environ.get("CAIRN_DSN"):
            parser.error("A dedicated CAIRN_DSN is required.")
        path = Path(os.environ["CAIRN_ATLAS_ROOT"]).resolve()
        if args.out:
            directory = args.out.absolute()
            directory.mkdir(mode=0o700, parents=True, exist_ok=False)
        else:
            runs = private_dir(Path.cwd() / ".runtime" / "pilot")
            directory = Path(tempfile.mkdtemp(dir=runs))
        print("Local run directory", directory, flush=True)
        cache = args.cache or directory / "collection"
        if not args.cache:
            collect(cache)
        # Only anonymous provenance, timings and predictions leave the
        # temporary evaluation store. The source cache remains local.
        with tempfile.TemporaryDirectory() as temp:
            data = run(cache, Path(temp))
        # The answer key is read only after every prediction is complete.
        from .score import public_files, recorded, summarize, verify_origins

        verify_origins(path, data)
        output = private_dir(directory / "results")
        for name, contents in public_files(data).items():
            atomic_write(output / name, contents.encode(), create=True)
        assert data == recorded(output)
        print("Completed using " + ("recorded GPU rankings" if args.cache else "live AtlasRAG"))
    summary = summarize(data)
    print(
        summary["tasks"],
        "distinct tasks,",
        summary["repeats"],
        "repeats,",
        summary["physical_searches"],
        "physical searches in source run",
    )
    for name, m in summary["arms"].items():
        print(
            name,
            "precision",
            m["precision"],
            "recall",
            m["recall"],
            "checklist",
            m["checklist"],
            "/",
            summary["rows_per_arm"],
        )


if __name__ == "__main__":
    main()
