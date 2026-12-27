"""Read-only configuration checks. No value is included in a diagnostic."""

import json
import re
from pathlib import Path

import click
from dotenv.parser import parse_stream

FILE = click.Path(exists=True, dir_okay=False, path_type=Path)


@click.group()
@click.version_option(package_name="cairn-p18-envscan")
def main():
    """Compare local configuration and templates."""


# Milestone 1
def bindings(path):
    try:
        with path.open(encoding="utf-8-sig") as stream:
            for item in parse_stream(stream):
                # The parser's mark includes any preceding blank lines.
                raw = item.original.string
                line = item.original.line + raw[: len(raw) - len(raw.lstrip())].count("\n")
                if item.error or (
                    item.key is not None
                    and not re.fullmatch(r"[A-Za-z_]\w*", item.key, re.ASCII)
                ):
                    yield line, None, "invalid"
                elif item.key is not None:
                    state = "bare" if item.value is None else "set" if item.value else "empty"
                    yield line, item.key, state
    except (OSError, UnicodeError):
        raise click.ClickException("Unreadable input") from None


def states(path):
    return {key: state for _, key, state in bindings(path) if key is not None}


def emit(data):
    click.echo(json.dumps(data, sort_keys=True))


@main.command()
@click.argument("source", type=FILE)
def inventory(source):
    """Report the final state of each syntactically valid declaration."""
    emit(states(source))


# Milestone 2
def difference(expected, actual):
    return {
        "missing": sorted(expected.keys() - actual.keys()),
        "extra": sorted(actual.keys() - expected.keys()),
    }


@main.command()
@click.argument("template", type=FILE)
@click.argument("source", type=FILE)
def compare(template, source):
    """Compare declared names, including empty and unassigned ones."""
    emit(difference(states(template), states(source)))


# Milestone 3
def problems(rows):
    seen = set()
    result = []
    for line, key, _ in rows:
        if key is None:
            result.append([line, "invalid"])
        elif key in seen:
            result.append([line, "duplicate"])
        else:
            seen.add(key)
    return result


@main.command()
@click.argument("source", type=FILE)
def lint(source):
    """Locate invalid syntax and duplicates without echoing source lines."""
    errors = problems(bindings(source))
    emit(errors)
    if errors:
        raise click.exceptions.Exit(1)


# Milestone 4
@main.command()
@click.argument("template", type=FILE)
@click.argument("source", type=FILE)
@click.option("--allow-extra", is_flag=True)
def gate(template, source, allow_extra):
    """Require valid, unambiguous declarations and populated required names."""
    required = list(bindings(template))
    provided = list(bindings(source))
    expected, actual = (
        {key: state for _, key, state in rows if key is not None}
        for rows in (required, provided)
    )
    report = difference(expected, actual)
    report["template"] = problems(required)
    report["source"] = problems(provided)
    report["unset"] = sorted(
        key for key in expected.keys() & actual.keys() if actual[key] != "set"
    )
    emit(report)
    if any(items for label, items in report.items() if not (allow_extra and label == "extra")):
        raise click.exceptions.Exit(1)
