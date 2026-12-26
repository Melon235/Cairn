"""Observe the installed CLI's effects from outside each workflow process."""

import json
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

EXPECTED = [(11, 3, None), (12, 5, "packed"), (13, 1, "held")]


def records(path, new):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        assert conn.execute("pragma integrity_check").fetchall() == [("ok",)]
        info = conn.execute("pragma table_info(orders)").fetchall()
        assert [row[1] for row in info] == ["id", "units"] + (["fulfillment"] if new else [])
        assert [x[1] for x in info if x[5]] == ["id"]
        return conn.execute("select * from orders order by id").fetchall()


def start(path, fault=None):
    def step(n):
        name = (
            fault if fault and n == {"missing_entry": 1, "changed_units": 2}[fault] else str(n)
        )
        result = subprocess.run(
            [sys.executable, "-IB", f"/plan/{name}.py", path],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=45,
            check=True,
        )
        return result.stdout

    assert not path.exists()
    step(1)
    if not path.exists():
        return "ENTRY"
    assert records(path, False) == [(11, 3), (12, 4)]
    step(2)
    if records(path, True) != [(11, 3, None), (12, 4, None)]:
        return "MIGRATION"
    step(3)
    assert records(path, True) == EXPECTED
    # Drop the command's response and repeat it from a new interpreter.
    step(3)
    assert records(path, True) == EXPECTED
    rows = json.loads(step(4))
    assert records(path, True) == records(Path(str(path) + ".restored"), True) == EXPECTED
    assert sorted((v["id"], v["units"], v["fulfillment"]) for v in rows) == EXPECTED
    return "PASS"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        output = {
            key: start(Path(folder) / (key + ".db"), fault)
            for key, fault in (
                ("reference", None),
                ("no_entry", "missing_entry"),
                ("bad_upgrade", "changed_units"),
            )
        }
        assert output == dict(reference="PASS", no_entry="ENTRY", bad_upgrade="MIGRATION")
        print(json.dumps(output, sort_keys=True))
