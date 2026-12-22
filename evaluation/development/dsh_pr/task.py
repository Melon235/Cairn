"""The single user turn is identical in each pair. No ticket numbers or reference patches."""

from runtime import G, read


def task(q):
    x = read(G / "cases.json")[str(q)]
    return (
        x["task"]
        + """

Implement the change directly in this Django checkout. Work independently and finish in one session. Edit Python source under django/ and add focused Django regression tests in new tests/<app>/test_*.py modules inside existing test apps. Do not edit existing tests, other files, or Git metadata. Exercise meaningful failure modes, not just the happy path. No network, installs, commits, helper agents or outside resources. Work with the current tree and available local history.

Use the command check <label> [more labels ...] for every test run. It invokes Django's own tests/runtests.py with SQLite and one worker, including your new tests. Use dotted test labels as needed. Run your new tests and relevant existing tests. If a test fails, fix the underlying problem and verify your changes. Leave no scratch files. Report the changes, tests actually run, failures and remaining limitations briefly. Budget your steps. Do not ask for further input."""
    )
