"""Replay-safe station log with additive corrections and a persistent cursor."""

import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

import click
from sqlite_utils import Database

DB = click.Path(dir_okay=False, path_type=Path)
LIMIT = 2**63 - 1


@click.group()
@click.version_option(package_name="cairn-p18-readings")
def main():
    """Import and synchronize a local station log."""


# Milestone 1
@contextmanager
def ledger(path, *, create=False):
    if not create and not path.is_file():
        raise click.ClickException("Log missing")
    try:
        db = Database(path)
        with closing(db.conn), db.conn:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            if create:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS readings (seq INTEGER PRIMARY KEY, "
                    "id TEXT UNIQUE NOT NULL, station TEXT NOT NULL, value INTEGER NOT NULL, "
                    "original TEXT REFERENCES readings(id))"
                )
            yield db
    except (sqlite3.Error, OverflowError):
        raise click.ClickException("Log transaction rejected") from None


def record(db, key, station, value, original=None):
    if (
        not all(isinstance(name, str) and name.strip() for name in (key, station))
        or type(value) is not int
        or not -LIMIT <= value <= LIMIT
    ):
        raise click.ClickException("Invalid reading")
    row = db.execute("SELECT station,value,original FROM readings WHERE id=?", [key]).fetchone()
    if row is None:
        db.execute(
            "INSERT INTO readings(id,station,value,original) VALUES(?,?,?,?)",
            [key, station, value, original],
        )
    elif tuple(row) != (station, value, original):
        raise click.ClickException("Conflicting reading")


@main.command()
@click.argument("database", type=DB)
@click.argument("source", type=click.File("r", encoding="utf-8"))
def load(database, source):
    """Import an entire batch or none of it."""
    try:
        rows = json.load(source)
    except ValueError:
        raise click.ClickException("Expected JSON") from None
    if not isinstance(rows, list) or not rows:
        raise click.ClickException("Expected readings")
    with ledger(database, create=True) as db:
        for row in rows:
            if not isinstance(row, dict) or set(row) != {"id", "station", "value"}:
                raise click.ClickException("Unexpected fields")
            record(db, row["id"], row["station"], row["value"])


# Milestone 2
@main.command()
@click.argument("database", type=DB)
def totals(database):
    """Count events and sum signed readings by station."""
    with ledger(database) as db:
        rows = list(
            db.query(
                "SELECT station, count(*) AS n, sum(value) AS total FROM readings GROUP BY station ORDER BY station"
            )
        )
    click.echo(json.dumps(rows, sort_keys=True))


# Milestone 3
@main.command()
@click.argument("database", type=DB)
@click.argument("original")
@click.argument("key")
@click.argument("delta", type=click.IntRange(-LIMIT, LIMIT))
def correct(database, original, key, delta):
    """Append a signed correction, keeping the original event unchanged."""
    with ledger(database) as db:
        found = db.execute(
            "SELECT station FROM readings WHERE id=? AND original IS NULL", [original]
        ).fetchone()
        if found is None:
            raise click.ClickException("Unknown original")
        record(db, key, found[0], delta, original)


# Milestone 4
@main.command()
@click.argument("database", type=DB)
@click.option("--after", type=click.IntRange(0, LIMIT), default=0)
@click.option("--size", type=click.IntRange(1, 100), default=20)
def page(database, after, size):
    """Resume after a durable sequence number, even across invocations."""
    with ledger(database) as db:
        items = list(
            db.query("SELECT * FROM readings WHERE seq > ? ORDER BY seq LIMIT ?", [after, size])
        )
    cursor = items[-1]["seq"] if items else after
    click.echo(json.dumps({"cursor": cursor, "items": items}, sort_keys=True))
