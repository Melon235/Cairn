"""Use the application CLI for changes, then inspect durable data from a separate connection."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from __main__ import check, rows

DB = "store.db"


def write(data):
    Path("source").write_text(json.dumps(data))


def execute(statement):
    with closing(sqlite3.connect(DB)) as db, db:
        db.execute(statement)


def stockbook(client, n):
    stock = [("A", 10), ("B", 1), ("C", 3), ("D", 0)]
    initial = [{"bin": k, "units": v} for k, v in stock]
    balances = "SELECT bin,units FROM stock ORDER BY bin"

    def transfer(*args, code=0, label="EXIT"):
        return client.cli("move", DB, *args, code=code, label=label)

    if n == 1:
        write([{"bin": "A", "units": True}])
        client.cli("seed", DB, "source", code=1, label="SEED")
        assert not Path(DB).exists()
        for bad in ([*initial, initial[0]], [*initial, {"bin": "Q", "units": -1}]):
            write(bad)
            client.cli("seed", DB, "source", code=1)
            if Path(DB).exists():
                assert rows("SELECT name FROM sqlite_master WHERE type='table'") == []
        write(initial)
        client.cli("seed", DB, "source")
        assert rows(balances) == stock
        client.cli("seed", DB, "source", code=1)
        assert rows(balances) == stock
    elif n == 2:
        client.cli("upgrade", DB, "--minimum", "-1", code=2)
        assert [r[1] for r in rows("PRAGMA table_info(stock)")] == ["bin", "units"]
        client.cli("upgrade", DB, "--minimum", 3)
        check("PRESERVE", rows(balances), stock)
        assert rows("SELECT minimum FROM stock ORDER BY bin") == [(3,)] * 4
        execute("UPDATE stock SET minimum=4 WHERE bin='D'")
        client.cli("upgrade", DB, "--minimum", 7)
        assert rows("SELECT minimum FROM stock ORDER BY bin") == [(3,), (3,), (3,), (4,)]
        assert rows(balances) == stock
    elif n == 3:
        transfer("A", "B", 8)
        after = [("A", 2), ("B", 9), ("C", 3), ("D", 0)]
        assert rows(balances) == after
        transfer("B", "unknown", 1, code=1, label="ROLLBACK")
        check("ROLLBACK", rows(balances), after)
        for args in (("A", "C", 9), ("B", "B", 1), ("unknown", "B", 1)):
            transfer(*args, code=1)
            assert rows(balances) == after
        transfer("B", "A", 0, code=2)
        execute(
            "CREATE TRIGGER block_credit BEFORE UPDATE OF units ON stock WHEN NEW.bin='D' "
            "BEGIN SELECT RAISE(ABORT,'unavailable'); END"
        )
        transfer("B", "D", 1, code=1)
        assert rows(balances) == after and rows("PRAGMA integrity_check") == [("ok",)]
    else:
        first = client.cli("shortages", DB)
        expected = [{"bin": "A", "needed": 1}, {"bin": "D", "needed": 4}]
        check("SHORTFALL", json.loads(first), expected)
        assert first == client.cli("shortages", DB)
        transfer("B", "A", 1)
        assert json.loads(client.cli("shortages", DB)) == expected[1:]
        assert rows("SELECT sum(units) FROM stock") == [(14,)]


def readings(client, n):
    initial = [("z", "Alfa", 4), ("a", "Beta", 0), ("y", "Alfa", -2), ("j", "alfa", -3)]
    view = "SELECT id,station,value FROM readings ORDER BY seq"

    def load(records, code=0, label="EXIT"):
        write([{"id": k, "station": s, "value": v} for k, s, v in records])
        client.cli("load", DB, "source", code=code, label=label)

    def summary():
        return json.loads(client.cli("totals", DB))

    totals = [
        {"station": "Alfa", "n": 2, "total": 2},
        {"station": "Beta", "n": 1, "total": 0},
        {"station": "alfa", "n": 1, "total": -3},
    ]
    if n == 1:
        load(initial)
        load(initial)
        assert rows(view) == initial
        load([("new", "Alfa", 9), ("z", "Alfa", 8)], code=1, label="REPLAY")
        check("REPLAY", rows(view), initial)
        load([("new", "Beta", True)], code=1)
        assert rows(view) == initial
    elif n == 2:
        check("GROUP", summary(), totals)
        assert summary() == totals
    elif n == 3:
        for _ in range(2):
            client.cli("correct", DB, "z", "c", "--", -3)
        check(
            "ORIGINAL",
            rows("SELECT id,station,value,original FROM readings ORDER BY seq"),
            [(*row, None) for row in initial] + [("c", "Alfa", -3, "z")],
        )
        for original, key in (("c", "nested"), ("missing", "next"), ("z", "z")):
            client.cli("correct", DB, original, key, 2, code=1)
        assert summary() == [{"station": "Alfa", "n": 3, "total": -1}, *totals[1:]]
        assert rows(view) == [*initial, ("c", "Alfa", -3)]
    else:

        def page(cursor):
            return json.loads(client.cli("page", DB, "--after", cursor, "--size", 2))

        first = page(0)
        assert first["cursor"] == 2 and [r["id"] for r in first["items"]] == ["z", "a"]
        load([("second", "Beta", 7)])
        second = page(first["cursor"])
        check("CURSOR", [r["id"] for r in second["items"]], ["y", "j"])
        third = page(second["cursor"])
        assert third["cursor"] == 6 and [r["id"] for r in third["items"]] == ["c", "second"]
        assert third["items"][0]["original"] == "z"
        assert page(6) == {"cursor": 6, "items": []}
        client.cli("page", DB, "--size", 0, code=2)
        assert rows("PRAGMA foreign_key_check") == []


CASES = {"stockbook": stockbook, "readings": readings}
