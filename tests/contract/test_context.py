import pytest

from cairn.context import TaskScope, match, path_matches
from cairn.models import Scope


@pytest.mark.parametrize(
    ("path", "pattern", "expected"),
    [
        ("src/a.py", "src/*.py", True),
        ("src/x/a.py", "src/*.py", False),
        ("src/a.py", "src/**/a.py", True),
        ("src/lib/core/a.py", "src/**/a.py", True),
        ("src/lib/core/a.md", "**/*.py", False),
        ("src/lib/c.py", "src/lib/[abc].py", True),
        ("src/abc/test_core.py", "**/test_*.py", True),
    ],
)
def test_segment_globs(path, pattern, expected):
    assert path_matches(path, pattern) == expected


def test_empty_or_ambiguous_scope():
    scoped = Scope(modules=["payments"])
    assert match(scoped, None)
    assert match(scoped, TaskScope(paths=["src/x"])) is None
    assert match(scoped, TaskScope(modules=["payments"]))
    assert not match(scoped, TaskScope(modules=["auth"]))


def test_or_scope_with_partial_dimensions_is_unknown_until_resolved():
    scoped = Scope(modules=["payments"], paths=["api/**"])
    assert match(scoped, TaskScope(paths=["db/example.py"])) is None
    assert match(scoped, TaskScope(paths=["db/example.py"], modules=["payments"]))
    assert match(scoped, TaskScope(paths=["api/pay.py"]))
    assert match(scoped, TaskScope(paths=["db/example.py"], modules=["import"])) is False
