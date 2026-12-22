"""Static source facts only. A Python package in the checkout is never imported."""

import ast

import pytest

from cairn.dsh_delivery import verified_locator
from cairn.dsh_exports import SYMBOL, bindings, locators
from cairn.safety import sha


def facts(code, path="pkg/__init__.py"):
    rows = [row.encode() for row in bindings(ast.parse(code), path)]
    assert all(SYMBOL.fullmatch(row) for row in rows)
    return rows


def test_real_lines_relative_aliases_public_filter_and_no_literal_values():
    code = (
        "from ..transport import (\n"
        "    allocate as parcel_slot,\n"
        "    notify,\n"
        ")\n"
        "VERSION: str = 'not-for-index'\n"
        "from . import _helper\n"
        "__all__: tuple = ('parcel_slot', 'VERSION', 'missing')\n"
    )
    rows = facts(code, "pkg/public.py")
    assert rows == ["parcel_slot:2 [__all__ ..transport.allocate]", "VERSION:5 [__all__]"]
    assert rows == list(locators(ast.parse(code), "pkg/public.py"))
    assert facts("from . import submit\nimport team.x as t\n") == [
        "submit:1 [import .submit]",
        "t:2 [import team.x]",
    ]
    assert not facts("import team.x\nfrom . import _unset\n")
    assert not facts("from __future__ import annotations\n")
    assert not facts("from . import submit\n", "pkg/ordinary.py")


@pytest.mark.parametrize(
    "other",
    [
        "__all__ = make_exports()",
        "__all__ = ['entry'] + extra",
        "__all__ = ['entry']\n__all__.append('second')",
        "__all__ = []",
        "__all__ = ['entry']\n__all__ += ['more']",
        "from .other import *",
        "from .another import entry",
        "if True:\n    entry = other",
        "del entry",
        "def entry(): pass",
        "try:\n    pass\nexcept Exception as entry: pass",
        "if available:\n    __all__ = ['entry']",
        "__all__ = [dynamic]",
        "match data:\n    case {'name': entry}: pass",
    ],
)
def test_ambiguous_or_dynamic_api_is_not_inferred(other):
    assert facts("from .alpha import entry\n" + other) == []


def test_verification_reconstructs_origin_and_checks_committed_content(tmp_path):
    code = b"from .alpha import entry as point\n"
    path = tmp_path / "__init__.py"
    path.write_bytes(code)
    (line,) = facts(code)
    record = {
        "title": path.name,
        "body": line,
        "sources": [{"kind": "code", "path": path.name, "content_sha256": sha(code)}],
    }
    assert verified_locator(tmp_path, record, line) == line
    wrong = line.replace("alpha", "elsewhere")
    assert verified_locator(tmp_path, dict(record, body=wrong), wrong) is None
    path.write_bytes(code + b"# drift\n")
    assert verified_locator(tmp_path, record, line) is None


def test_only_literal_module_constants_with_unique_writes_become_positions():
    code = (
        "SLOT_LIMIT: Final[int] = -42\n"
        "_INTERNAL_BUCKETS = {'only-value': [1, 2], 'enabled': (False, None)}\n"
        "PUBLIC_TAG = 'not in memory'\n"
        "__all__ = ['PUBLIC_TAG']\n"
        "LIMIT = estimate()\n"
        "owner = 'lowercase'\n"
        "FLAG = True\n"
        "if condition: FLAG = False\n"
        "RETIRED = 4\n"
        "del RETIRED\n"
        "DEFERRED: int\n"
        "class Example:\n    NESTED = 5\n"
        "def wrapper():\n    LOCAL = 'ignore'\n"
        "MUTATED = 6\n"
        "def call(value=(MUTATED := 7)): pass\n"
    )
    lines = list(locators(ast.parse(code), "pkg/policy.py"))
    assert all(SYMBOL.fullmatch(line) for line in lines)
    assert lines == [
        "Example:12",
        "wrapper:14",
        "call:17",
        "PUBLIC_TAG:3 [__all__]",
        "SLOT_LIMIT:1 [constant]",
        "_INTERNAL_BUCKETS:2 [constant]",
    ]


@pytest.mark.parametrize(
    "expr",
    [
        "'x' + 'y'",
        "side_effect()",
        "PLACEHOLDER",
        "[f(x) for x in data]",
        "{**other}",
        "(*existing,)",
        "f'text{call()}'",
        "...",
        "obj.key",
        "-True",
    ],
)
def test_runtime_expressions_are_never_reported_as_literal_constants(expr):
    assert not list(locators(ast.parse(f"MAX_ITEMS = {expr}"), "pkg/example.py"))
    assert not list(
        locators(ast.parse("from .constants import *\nTOTAL = 2"), "pkg/example.py")
    )


def test_large_verified_locators_use_only_published_positions_and_recheck_every_digest(
    tmp_path,
):
    from cairn.dsh_delivery import LocatorVerifier
    from cairn.dsh_exports import parse_source
    from cairn.safety import MAX_FILE

    code = b"#" + b"A" * (450 * 1024) + b"\nDEFAULT_BATCH_SIZE = 5\ndef send(): pass\n"
    path = tmp_path / "demo.py"
    path.write_bytes(code)
    cache = {}
    line = "DEFAULT_BATCH_SIZE:2 [constant]"
    lookup = LocatorVerifier(tmp_path, cache)
    assert lookup.read(path.name, sha(code), line) == (line,)
    assert len(cache) == 1 and next(iter(cache.values())) == (line,)
    assert not lookup.read(path.name, sha(code), line.replace(":2", ":3"))
    assert not lookup.read(path.name, sha(code), line.replace("[constant]", "[__all__]"))
    path.write_bytes(code + b"# drift\n")
    assert not lookup.read(path.name, sha(code), line)
    path.write_bytes(code)
    lookup.remaining = 1024
    assert not lookup.read(path.name, sha(code), line)
    assert parse_source(b"#" * (MAX_FILE + 1)) is None
    assert parse_source(b"1+" * 200_000 + b"1") is None


def test_overflow_preserves_distinct_categories_and_both_ends_of_the_file():
    from cairn.dsh_history import _select

    symbol_rows = [f"method_name_{i}:{i + 1}" for i in range(2000)]
    constants = [f"MAX_ROWS_{i}:{i + 3} [constant]" for i in range(1000)]
    package = ["alias:2 [__all__ .thing]"]
    selected, n_bindings, n_constants, omissions = _select((symbol_rows, package, constants))
    assert n_bindings == 1 and n_constants > 0 and omissions == 3001 - len(selected)
    assert sum(len(line.encode()) + 1 for line in selected) <= 12_000
    assert {
        symbol_rows[0],
        symbol_rows[999],
        symbol_rows[-1],
        package[0],
        constants[0],
        constants[499],
        constants[-1],
    } <= set(selected)
    assert _select((symbol_rows, package, constants))[0] == selected
