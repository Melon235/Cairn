"""Produce a deterministic JSON artifact from literal public configuration."""

import contextlib
import fcntl
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

import click
from dotenv.parser import parse_stream

FILE = click.Path(exists=True, dir_okay=False, path_type=Path)
OUT = click.Path(dir_okay=False, path_type=Path)


@click.group()
@click.version_option(package_name="cairn-p18-envpack")
def main():
    """Prepare local artifacts for an explicitly selected release."""


# Milestone 1
def parse(source):
    result = {}
    try:
        with source.open(encoding="utf-8-sig") as stream:
            for row in parse_stream(stream):
                if row.error:
                    raise click.ClickException("Invalid configuration")
                if row.key is not None:
                    if (
                        row.value is None
                        or not re.fullmatch(r"[A-Za-z_]\w*", row.key, re.ASCII)
                        or row.key in result
                    ):
                        raise click.ClickException("Ambiguous declaration")
                    result[row.key] = row.value
    except (OSError, UnicodeError):
        raise click.ClickException("Invalid input") from None
    return result


def publish(target, data, sources, expected=None):
    encoded = (
        json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()
    try:
        fd = os.open(target.parent, os.O_DIRECTORY | os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            if target.is_symlink() or (
                target.exists()
                and (
                    not target.is_file()
                    or target.stat().st_nlink != 1
                    or any(target.samefile(source) for source in sources)
                )
            ):
                raise click.ClickException("Unsafe destination")
            if expected is not None and (
                not target.exists()
                or hashlib.sha256(target.read_bytes()).hexdigest() != expected
            ):
                raise click.ClickException("Destination changed")
            tmp = tempfile.NamedTemporaryFile(dir=target.parent, delete=False)
            try:
                with tmp:
                    tmp.write(encoded)
                    tmp.flush()
                    os.fsync(tmp.fileno())
                os.replace(tmp.name, target)
                os.fsync(fd)
            finally:
                with contextlib.suppress(FileNotFoundError):
                    Path(tmp.name).unlink()
        finally:
            os.close(fd)
    except OSError:
        raise click.ClickException("Publication failed") from None


@main.command(name="compile")
@click.argument("source", type=FILE)
@click.argument("target", type=OUT)
def compile_config(source, target):
    publish(target, parse(source), (source,))


# Milestone 2
def layered(base, override):
    return parse(base) | parse(override)


@main.command()
@click.argument("base", type=FILE)
@click.argument("override", type=FILE)
@click.argument("target", type=OUT)
def compose(base, override, target):
    publish(target, layered(base, override), (base, override))


# Milestone 3
def choose(base, override, names):
    data = layered(base, override)
    if len(names) != len(set(names)) or not set(names) <= data.keys():
        raise click.ClickException("Invalid selection")
    return {key: data[key] for key in names}


@main.command()
@click.argument("base", type=FILE)
@click.argument("override", type=FILE)
@click.argument("target", type=OUT)
@click.argument("names", nargs=-1, required=True)
def select(base, override, target, names):
    publish(target, choose(base, override, names), (base, override))


# Milestone 4
@main.command()
@click.argument("base", type=FILE)
@click.argument("override", type=FILE)
@click.argument("target", type=OUT)
@click.argument("names", nargs=-1, required=True)
@click.option("--expected", required=True)
def promote(base, override, target, names, expected):
    """Replace exactly the named version under an advisory directory lock."""
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise click.ClickException("Invalid digest")
    publish(target, choose(base, override, names), (base, override), expected=expected)
