"""Pinned runner for the public smoke test. No secrets, no hidden cases or reference."""

import json
import sys
import time
from pathlib import Path

from cairn.claims import TestBatch
from cairn.probes import isolated, sandbox, sources
from cairn.safety import sha


def check():
    repo = Path.cwd()
    request = json.load(sys.stdin)
    files = sources(repo, ("app/service", "app/rates/z00", "tests/public"))
    selector = "tests/public/test_minimum.py::test_public"
    if sha(files[selector.split("::")[0]]) != request["pin"]:
        raise ValueError
    run = isolated(
        sandbox(repo),
        files,
        dict(adapter="pytest_minimum", selectors=[selector]),
        time.monotonic() + 30,
    )
    if (
        not isinstance(run, TestBatch)
        or not run.collection_ok
        or run.exit_code not in (0, 1)
        or len(run.outcomes) != 1
        or run.owners != (0,)
        or run.outcomes[0].case != sha(selector.encode())
    ):
        raise ValueError
    status = run.outcomes[0].status
    if status not in {"passed", "failed"} or (status == "passed") != (run.exit_code == 0):
        raise ValueError
    return status


if __name__ == "__main__":
    try:
        value = check()
    except Exception:
        value = "unknown"
    print(json.dumps(dict(smoke=value)))
