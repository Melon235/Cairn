"""A local versioned notebook with a metadata-only change feed."""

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
        "CREATE TABLE IF NOT EXISTS notes "
        "(id INTEGER PRIMARY KEY, text TEXT, version INTEGER NOT NULL, deleted INTEGER NOT NULL)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS changes "
        "(seq INTEGER PRIMARY KEY, id INTEGER, version INTEGER, deleted INTEGER)"
    )


def read_body():
    data = request.json
    if not isinstance(data, dict) or set(data) != {"text"}:
        abort(400, "Expected text")
    text = data["text"]
    if not isinstance(text, str) or not text.strip() or len(text) > 4096:
        abort(400, "Invalid note")
    return text


def lookup(db, key):
    valid_id(key)
    row = db.execute(
        "SELECT id,text,version FROM notes WHERE id=? AND deleted=0", (key,)
    ).fetchone()
    if row is None:
        abort(404, "Unknown note")
    return dict(row)


def tag(note):
    return '"{}-{}"'.format(note["id"], note["version"])


def track(db, key):
    db.execute(
        "INSERT INTO changes(id,version,deleted) SELECT id,version,deleted FROM notes WHERE id=?",
        (key,),
    )


@app.post("/notes")
def create():
    text = read_body()
    with transaction() as db:
        prepare(db)
        key = db.execute(
            "INSERT INTO notes(text,version,deleted) VALUES(?,1,0)", (text,)
        ).lastrowid
        track(db, key)
        note = lookup(db, key)
    response.status = 201
    response.set_header("Location", f"/notes/{key}")
    response.set_header("ETag", tag(note))
    return note


@app.get("/notes/<key:int>")
def read(key):
    with transaction() as db:
        prepare(db)
        note = lookup(db, key)
    response.set_header("ETag", tag(note))
    return note


# Milestone 2
def check_version(note):
    expected = request.get_header("If-Match")
    if expected is None:
        abort(428, "Version required")
    if expected != tag(note):
        abort(412, "Version mismatch")


@app.put("/notes/<key:int>")
def update(key):
    text = read_body()
    with transaction() as db:
        prepare(db)
        check_version(lookup(db, key))
        db.execute("UPDATE notes SET text=?, version=version+1 WHERE id=?", (text, key))
        track(db, key)
        note = lookup(db, key)
    response.set_header("ETag", tag(note))
    return note


# Milestone 3
@app.delete("/notes/<key:int>")
def remove(key):
    with transaction() as db:
        prepare(db)
        check_version(lookup(db, key))
        db.execute(
            "UPDATE notes SET text=NULL, deleted=1, version=version+1 WHERE id=?", (key,)
        )
        track(db, key)
    response.status = 204
    return ""


# Milestone 4
@app.get("/changes")
def changes():
    raw = request.query.get("after", "0")
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 19 or int(raw) >= 2**63:
        abort(400, "Invalid cursor")
    after = int(raw)
    with transaction() as db:
        prepare(db)
        rows = [
            dict(r)
            for r in db.execute(
                "SELECT seq,id,version,deleted FROM changes WHERE seq > ? ORDER BY seq LIMIT 100",
                (after,),
            )
        ]
    return {"items": rows, "cursor": rows[-1]["seq"] if rows else after}
