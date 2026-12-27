"""Versioned public application sources. Cut a prefix before the next user requirement."""

import ast
import csv
import hashlib
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
TICKETS = "6954654baaa428326015abae9dbd21c8ef153dd2d5045e4ae7f473206596dd02"
PRODUCTS = {
    "dotenv": ("envscan", "envpack"),
    "sqlite": ("stockbook", "readings"),
    "bottle": ("notebook_api", "room_api"),
}
DEPENDENCIES = {
    "dotenv": ["python-dotenv==1.2.2", "click==8.2.1"],
    "sqlite": ["sqlite-utils==3.38", "click==8.1.7"],
    "bottle": ["bottle==0.13.4"],
}
PROJECT = {app: key for key, names in PRODUCTS.items() for app in names}
MARKER = re.compile(r"^# Milestone ([1-4])$", re.MULTILINE)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def file(path):
    require(
        path.resolve() == path and path.is_file() and path.stat().st_nlink == 1, "Bad input"
    )
    return path.read_bytes()


def tickets():
    body = file(HERE / "tickets.tsv")
    require(digest(body) == TICKETS, "Public requirements changed")
    rows = list(csv.DictReader(body.decode().splitlines(), delimiter="\t"))
    expected = [(project, app, str(n)) for app, project in PROJECT.items() for n in range(1, 5)]
    require(
        [(r["project"], r["application"], r["step"]) for r in rows] == expected
        and len(set(r["fault"] for r in rows)) == 24,
        "Task coverage",
    )
    return {(row["application"], int(row["step"])): row for row in rows}


def source(app, step, change=None):
    require(app in PROJECT and type(step) is int and 0 <= step <= 4, "Unknown build")
    text = file(HERE / "apps" / (app + ".py")).decode()
    sections = list(MARKER.finditer(text))
    require([m[1] for m in sections] == list("1234"), "Stages missing")
    stop = sections[step].start() if step < 4 else len(text)
    part = text[:stop].rstrip() + "\n"
    if change is not None:
        before, after = change
        require(
            step > 0
            and before != after
            and part.count(before) == 1
            and part.index(before) > sections[step - 1].start(),
            "Ambiguous mutation or changed earlier code",
        )
        part = part.replace(before, after)
    ast.parse(part)
    return part.encode()


def script(app):
    return app.replace("_", "-")


def version(step):
    return f"0.{step}.0"


def distribution(app, step, change=None):
    code = source(app, step, change)
    command = script(app)
    dependencies = ", ".join(f'"{d}"' for d in DEPENDENCIES[PROJECT[app]])
    build = f"""[build-system]
requires = ["setuptools", "wheel"]
build-backend = "setuptools.build_meta"

[project]
name = "cairn-p18-{command}"
version = "{version(step)}"
requires-python = ">=3.11,<3.12"
dependencies = [{dependencies}]

[project.scripts]
{command} = "{app}:main"

[tool.setuptools]
py-modules = ["{app}"]
"""
    return {app + ".py": code, "pyproject.toml": build.encode()}


def fingerprint(files):
    """Commit to file names and raw bytes, independent of Git timestamps or paths."""
    return digest("".join(f"{digest(files[p])}  {p}\n" for p in sorted(files)).encode())
