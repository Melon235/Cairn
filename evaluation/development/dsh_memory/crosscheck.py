"""Offline diagnostic. Run each sealed suite alone against the peer's production patch."""

import sys
import tempfile
from pathlib import Path

from common import HERE, W, guard
from grade import restored
from rejudge import copy_change
from runtime import read, sha, write

PROOF = W / "proof"
FOLDER = W / "crosscheck"


def cell(job, peer, run):
    assert job["q"] == peer["q"] and job["arm"] != peer["arm"]
    author = PROOF / "runs" / job["slot"]
    implementation = PROOF / "runs" / peer["slot"]
    sources = read(implementation / "verdict.json")["sources"]
    tests = read(author / "verdict.json")["new_tests"]
    labels = [path[6:-3].replace("/", ".") for path in tests]
    outcomes = read(author / "observed.json")
    prefixes = tuple(label + "." for label in labels)
    ids = {
        name
        for name, event in outcomes["student"]["events"].items()
        if name.startswith(prefixes) and event == "pass"
    }
    reference = {k for k in ids if outcomes["reference"]["events"].get(k) == "pass"}
    target = FOLDER / (job["slot"] + ".json")
    if run:
        with tempfile.TemporaryDirectory(dir=W) as tmp:
            where = Path(tmp)
            for root, files in [(author, tests), (implementation, sources)]:
                for path, sig in files.items():
                    copy_change(root, where, path, sig)
            result = restored(job["q"], where, "student", sources, tests, labels)
            assert result["events"]
            write(target, result)
    result = read(target)
    shared = {k for k in ids if result["events"].get(k) == "pass"}
    return dict(
        q=job["q"],
        tests=job["arm"],
        production=peer["arm"],
        test_slot=job["slot"],
        peer_slot=peer["slot"],
        author_passed=len(ids),
        peer_passed=len(shared),
        reference_and_author_passed=len(reference),
        reference_and_author_passed_peer_failed=sorted(reference & result["issues"].keys()),
        reference_and_peer_failed=sorted((ids - reference) & result["issues"].keys()),
        missing_or_skipped=sorted(ids - shared - result["issues"].keys()),
        issues=result["issues"],
        events_sha256=sha(target.read_bytes()),
    )


def main():
    guard()
    if sys.argv[1:] not in (["--observe"], ["--check"]):
        sys.exit("Choose --observe on the original workspace or --check on the proof.")
    assert (PROOF / "results.json").read_bytes() == (HERE / "results.json").read_bytes()
    frozen = read(PROOF / "freeze.json")
    assert frozen == read(HERE / "frozen.json")
    run = sys.argv[1:] == ["--observe"]
    if run:
        FOLDER.mkdir()
    cells = []
    for job in frozen["order"]:
        [peer] = [j for j in frozen["order"] if j["q"] == job["q"] and j["arm"] != job["arm"]]
        item = cell(job, peer, run)
        print(
            job["q"],
            job["arm"],
            "tests against",
            peer["arm"],
            item["peer_passed"],
            "of",
            item["author_passed"],
            "jointly green failures",
            len(item["reference_and_author_passed_peer_failed"]),
            flush=True,
        )
        cells.append(item)
    data = dict(posthoc=True, official_score_changed=False, cells=cells)
    if run:
        write(FOLDER / "summary.json", data)
    else:
        assert read(HERE / "crosscheck.json") == read(FOLDER / "summary.json") == data


if __name__ == "__main__":
    main()
