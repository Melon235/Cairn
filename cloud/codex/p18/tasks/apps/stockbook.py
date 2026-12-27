"""Local stock transfers, upgrades and restocking reports."""

import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

import click
from sqlite_utils import Database

DB = click.Path(dir_okay=False, path_type=Path)
MAX = 2**63 - 1


@click.group()
@click.version_option(package_name="cairn-p18-stockbook")
def main():
    """Track inventory across locations."""


# Milestone 1
@contextmanager
def transaction(path, *, create=False):
    if not create and not path.is_file():
        raise click.ClickException("Database missing")
    try:
        db = Database(path)
        with closing(db.conn), db.conn:
            db.execute("BEGIN IMMEDIATE")
            yield db
    except (sqlite3.Error, OverflowError):
        raise click.ClickException("Inventory transaction rejected") from None


@main.command()
@click.argument("database", type=DB)
@click.argument("source", type=click.File("r", encoding="utf-8"))
def seed(database, source):
    """Load a previously empty warehouse from an array of locations."""
    try:
        rows = json.load(source)
    except ValueError:
        raise click.ClickException("Expected JSON") from None
    if not isinstance(rows, list) or not rows:
        raise click.ClickException("Empty list")
    for row in rows:
        if (
            not isinstance(row, dict)
            or set(row) != {"bin", "units"}
            or not isinstance(row["bin"], str)
            or not row["bin"].strip()
            or type(row["units"]) is not int
            or not 0 <= row["units"] <= MAX
        ):
            raise click.ClickException("Invalid stock")
    with transaction(database, create=True) as db:
        db.execute(
            "CREATE TABLE stock (bin TEXT PRIMARY KEY, units INTEGER NOT NULL CHECK (units >= 0))"
        )
        db.conn.executemany("INSERT INTO stock VALUES (:bin,:units)", rows)


# Milestone 2
@main.command()
@click.argument("database", type=DB)
@click.option("--minimum", type=click.IntRange(0, MAX), required=True)
def upgrade(database, minimum):
    """Add the reorder point once. Leave any locally configured points untouched."""
    with transaction(database) as db:
        if "minimum" not in db["stock"].columns_dict:
            db.execute(
                "ALTER TABLE stock ADD COLUMN minimum INTEGER NOT NULL DEFAULT 0 CHECK(minimum >= 0)"
            )
            db.execute("UPDATE stock SET minimum=?", [minimum])


# Milestone 3
@main.command()
@click.argument("database", type=DB)
@click.argument("origin")
@click.argument("target")
@click.argument("amount", type=click.IntRange(1, MAX))
def move(database, origin, target, amount):
    """Debit only if both sides of the transfer can commit."""
    if origin == target:
        raise click.ClickException("Choose two locations")
    with transaction(database) as db:
        if "minimum" not in db["stock"].columns_dict:
            raise click.ClickException("Upgrade required")
        debit = db.execute(
            "UPDATE stock SET units=units-? WHERE bin=? AND units>=?", [amount, origin, amount]
        )
        if debit.rowcount != 1:
            raise click.ClickException("Insufficient stock")
        credit = db.execute(
            "UPDATE stock SET units=units+? WHERE bin=? AND units<=?",
            [amount, target, MAX - amount],
        )
        if credit.rowcount != 1:
            raise click.ClickException("Invalid destination")


# Milestone 4
@main.command()
@click.argument("database", type=DB)
def shortages(database):
    """Report positive shortfalls in a stable order."""
    with transaction(database) as db:
        result = list(
            db.query(
                "SELECT bin, minimum-units AS needed FROM stock WHERE units < minimum ORDER BY bin"
            )
        )
    click.echo(json.dumps(result, sort_keys=True))
