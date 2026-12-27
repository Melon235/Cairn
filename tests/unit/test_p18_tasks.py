"""Public engineering artifacts are checked as data. No source execution or downloads."""

import ast
import csv
import json
import tomllib

import pytest

from cloud.codex.p18.tasks.catalogue import (
    DEPENDENCIES,
    HERE,
    PROJECT,
    distribution,
    script,
    source,
    tickets,
    version,
)
from cloud.codex.p18.tasks.display import trace_display
from cloud.codex.p18.tasks.mutations import FAULTS
from cloud.codex.p18.tasks.review import clients, packages, summary


@pytest.mark.parametrize("app", PROJECT)
def test_application_is_cumulative_and_changes_only_the_current_feature(app):
    catalog = tickets()
    previous = source(app, 0)
    for step in range(1, 5):
        files = distribution(app, step)
        project = tomllib.loads(files["pyproject.toml"].decode())["project"]
        assert project["dependencies"] == DEPENDENCIES[PROJECT[app]]
        assert project["version"] == version(step)
        assert project["scripts"] == {script(app): app + ":main"}
        code = files[app + ".py"]
        before, after = FAULTS[catalog[app, step]["fault"]]
        altered = source(app, step, (before, after))
        assert code.startswith(previous) and altered.startswith(previous)
        assert code.replace(before.encode(), after.encode(), 1) == altered
        assert ast.dump(ast.parse(code)) != ast.dump(ast.parse(altered))
        assert not any(f"# Milestone {n}".encode() in code for n in range(step + 1, 5))
        previous = code
    assert previous == (HERE / "apps" / (app + ".py")).read_bytes()


@pytest.mark.parametrize(
    ("row", "change"),
    [
        (0, {"head": "other"}),
        (0, {"revision": "old"}),
        (0, {"partial": True}),
        (0, {"degraded": True}),
        (0, {"items": [{"ref": "E1"}]}),
        (0, {"minimum": {"M1": "NOT_RUN"}}),
        (1, {"included": True}),
        (2, {"seq": 2}),
        (3, {"request": 2}),
        (4, {"complete": False}),
        (4, {"terminal": "aborted"}),
    ],
)
def test_empty_marker_requires_independent_proof(tmp_path, row, change):
    events = [
        dict(
            event="recall",
            head="commit",
            revision="revision",
            partial=False,
            degraded=False,
            items=[],
            minimum={},
            ranking="LOCAL_BM25",
        ),
        *(dict(event="request", request=n, included=False) for n in [1, 2, 3]),
        dict(event="end", complete=True, terminal="completed"),
    ]
    for n, e in enumerate(events, 1):
        e.update(schema=1, seq=n)
    log = tmp_path / "trace/cairn-fixture.jsonl"
    log.parent.mkdir()
    log.touch(mode=0o600)

    def check():
        log.write_text("".join(json.dumps(e) + "\n" for e in events))
        return trace_display(tmp_path, "G", [False] * 3, "commit", "revision")

    assert check() == 0
    events[row].update(change)
    with pytest.raises(AssertionError):
        check()


def test_public_cases_fail_closed():
    with pytest.raises(ValueError):
        source("envscan", 2, ("def inventory", "def no_inventory"))
    with pytest.raises(ValueError):
        source("envscan", 1, ("if", "elif"))
    for step in (-1, 5, True):
        with pytest.raises(ValueError):
            source("envscan", step)
    with pytest.raises(ValueError):
        source("../envscan", 1)


def test_reports_join_installation_and_delivery_by_exact_sources():
    deliveries = clients(packages())
    result = summary(deliveries)
    assert result["N"] == result["G"] == result["B"] == 24
    assert result["exchanges"] == 240 and result["later_guided"] == 36
    for app in PROJECT:
        for stage in range(1, 5):
            assert len({deliveries[app, arm, stage]["files_sha256"] for arm in "NGB"}) == 1


def tamper(tmp_path, name, field, value):
    with (HERE / name).open(newline="") as f:
        data = list(csv.DictReader(f))
    if field == "drop":
        data.pop()
    elif field == "duplicate":
        data[-1] = data[0].copy()
    else:
        data[-1][field] = value
    path = tmp_path / name
    with path.open("x", newline="") as f:
        table = csv.DictWriter(f, fieldnames=list(data[0]))
        table.writeheader()
        table.writerows(data)
    return path


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("drop", None),
        ("duplicate", None),
        ("older_wheel", "0" * 64),
        ("fault", "BARE"),
        ("files_sha256", "0" * 64),
        ("fault_actions", "0"),
    ],
)
def test_detect_invalid_application_record(tmp_path, field, value):
    with pytest.raises(ValueError):
        packages(tamper(tmp_path, "applications.csv", field, value))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("drop", None),
        ("duplicate", None),
        ("local_exchanges", "1"),
        ("dsh_rendered", "invalid"),
        ("check", "CLAIMED"),
        ("files_sha256", "0" * 64),
        ("guided_visible", "3"),
    ],
)
def test_detect_invalid_client_summary(tmp_path, field, value):
    built = packages()
    with pytest.raises(ValueError):
        clients(built, tamper(tmp_path, "clients.csv", field, value))
