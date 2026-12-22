"""Apply the original isolated judge, then audit the common visible tests on each patch."""

import sys
from concurrent.futures import ThreadPoolExecutor

from common import HERE, W, guard, identity
from grade import evaluate, restored
from runtime import read, sha, stamp, write


def grade(job):
    slot, q = job["slot"], job["q"]
    folder = W / "runs" / slot
    finish = read(folder / "finish.json")
    assert finish["state"] != "infrastructure"
    assert finish["seal"] == sha((folder / "session.json").read_bytes())
    case = read(W / "freeze.json")["tasks"][q]
    verdict = evaluate(slot, q)
    visible = restored(q, folder, "student", verdict["sources"], {}, case["suites"])
    assert visible["events"], "Visible replay failed to start"
    required = sorted(
        k
        for k, v in read(W / "calibration" / q / "base.json")["events"].items()
        if v == "pass" and k not in case["retired"]
    )
    assert stamp(required) == case["minimum_sha256"]
    write(folder / "visible.json", visible)
    print(
        slot,
        "isolated minimum",
        sum(visible["events"].get(k) == "pass" for k in required),
        len(required),
        flush=True,
    )


def main():
    guard()
    frozen = read(W / "freeze.json")
    assert frozen == read(HERE / "frozen.json") and frozen["files"] == identity()
    for job in frozen["order"]:
        assert (W / "runs" / job["slot"] / "finish.json").is_file()
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(grade, frozen["order"]))


if __name__ == "__main__":
    if sys.argv[1:] != ["--offline"]:
        sys.exit("Choose --offline")
    main()
