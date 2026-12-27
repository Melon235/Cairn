"""Same-day meeting rooms with half-open local minute intervals."""

import sqlite3
import sys
from contextlib import closing, contextmanager
from pathlib import Path
from wsgiref.simple_server import make_server

from bottle import Bottle, abort, request, response

app = Bottle()
database = None


def main():
    """Serve one local data file on a loopback-only, OS-assigned port."""
    global database
    if len(sys.argv) != 2:
        raise SystemExit("Expected a database file")
    database = Path(sys.argv[1])
    with make_server("127.0.0.1", 0, app) as server:
        print(server.server_port, flush=True)
        server.serve_forever()


@app.get("/health")
def health():
    return {"ok": True}


@contextmanager
def transaction():
    with closing(sqlite3.connect(database)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        yield db


def valid_id(key):
    if not 1 <= key < 2**63:
        abort(404, "Unknown record")


# Milestone 1
def prepare(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS bookings ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, room TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL)"
    )


def interval():
    data = request.json
    if (
        not isinstance(data, dict)
        or set(data) != {"room", "start", "end"}
        or not isinstance(data["room"], str)
        or not data["room"].strip()
        or len(data["room"]) > 64
        or type(data["start"]) is not int
        or type(data["end"]) is not int
        or not 0 <= data["start"] < data["end"] <= 1440
    ):
        abort(400, "Invalid booking")
    return data


def check(db, data, *, excluding=0):
    overlap = db.execute(
        "SELECT id FROM bookings WHERE room=? AND id!=? AND start < ? AND end > ?",
        (data["room"], excluding, data["end"], data["start"]),
    ).fetchone()
    if overlap:
        abort(409, "Occupied")


@app.post("/bookings")
def book():
    data = interval()
    with transaction() as db:
        prepare(db)
        check(db, data)
        key = db.execute(
            "INSERT INTO bookings(room,start,end) VALUES(:room,:start,:end)", data
        ).lastrowid
    response.status = 201
    return {"id": key, **data}


# Milestone 2
@app.get("/bookings")
def bookings():
    room = request.query.get("room")
    if not room:
        abort(400, "Choose a room")
    with transaction() as db:
        prepare(db)
        rows = db.execute("SELECT * FROM bookings WHERE room=? ORDER BY start,id", (room,))
        return {"items": [dict(row) for row in rows]}


# Milestone 3
@app.put("/bookings/<key:int>")
def reschedule(key):
    valid_id(key)
    data = interval()
    with transaction() as db:
        prepare(db)
        current = db.execute("SELECT room FROM bookings WHERE id=?", (key,)).fetchone()
        if current is None:
            abort(404, "Unknown booking")
        if current["room"] != data["room"]:
            abort(400, "Different room")
        check(db, data, excluding=key)
        db.execute(
            "UPDATE bookings SET start=?,end=? WHERE id=?", (data["start"], data["end"], key)
        )
    return {"id": key, **data}


# Milestone 4
@app.delete("/bookings/<key:int>")
def cancel(key):
    valid_id(key)
    with transaction() as db:
        prepare(db)
        db.execute("DELETE FROM bookings WHERE id=?", (key,))
    response.status = 204
    return ""
