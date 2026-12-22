"""Offline checks for the fixed comparison. No service, trial or model required."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge import Reader  # noqa: E402


def test_policy_and_addresses_are_both_pinned(monkeypatch):
    r = Reader(Path("/unused"), Path("/unused/cli"), "atlas-required", "task", "code", "rev")
    called = []
    expected = dict(task="task", max_bytes=3800, details=True, check_root="tests")
    argv = ["dsh-recall", "--host-json", "--retrieval", "atlas-required"]
    item = dict(page_id="p", page_version="v", section_id="s")
    current = dict(
        project="django",
        head="code",
        revision="rev",
        indexed="rev",
        snapshot="snap",
        wiki=[item],
        evidence=[],
        more=[],
    )
    address = dict(
        id="p", version="v", section_id="s", offset=0, revision="rev", snapshot="snap"
    )

    def invoke(args, data):
        called.append(args)
        if args == argv:
            return {"memory": current}
        return {"authority": False, "version": "v"}

    monkeypatch.setattr(r, "_invoke", invoke)
    for args, data in (
        (argv[:-1] + ["auto"], expected),
        (["dsh-recall"], expected),
        (argv, {**expected, "task": "another"}),
        (argv, {**expected, "scope": {}}),
        (["dsh-read"], address),
    ):
        with pytest.raises(ValueError):
            r.handle(args, data)
    assert not called
    r.handle(argv, expected)
    with pytest.raises(ValueError):
        r.handle(argv, expected)
    with pytest.raises(ValueError):
        r.handle(["dsh-read"], address)
    r.delivered = True
    for key in (*address.keys(), "scope"):
        with pytest.raises(ValueError):
            r.handle(["dsh-read"], {**address, key: "other"})
    for offset in (False, -1, 0.5):
        with pytest.raises(ValueError):
            r.handle(["dsh-read"], {**address, "offset": offset})
    r.handle(["dsh-read"], address)
    assert called == [argv, ["dsh-read"]]


def test_tally_does_not_count_deferred_titles_or_duplicate_files():
    from probe import score

    fact = dict(kind="IMPLEMENTATION_FACT", title="django/db/models/sql/query.py")
    second = dict(kind="IMPLEMENTATION_FACT", title="django/db/models/fields/json.py")
    invisible = dict(kind="IMPLEMENTATION_FACT", title="django/db/models/lookups.py")
    display = dict(
        evidence=[fact, fact, second],
        more=[invisible],
        rules=[],
        wiki=[],
        ranking="x",
        partial=True,
    )
    result = score("22040", display)
    assert (
        result["hits"] == 1 and result["shown"] == 2 and result["adjacent"] == [second["title"]]
    )
    assert result["all_primary"] == [fact["title"]]
    zero = score("22040", {**display, "evidence": []})
    assert zero["hits"] == 0 and zero["shown"] == 0


def test_visible_check_label_must_name_the_real_test_and_an_assertion(tmp_path):
    from probe import verify_labels

    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "refund.py").write_text(
        "class RefundCases:\n"
        "    def test_limit(self):\n"
        "        value = 4\n"
        "        self.assertEqual(value, 4)\n"
    )
    target = dict(
        path="tests/refund.py", check_label="refund.RefundCases.test_limit", assertion_line=4
    )

    def verify(**updates):
        verify_labels(tmp_path, {"evidence": [{"tests": [{**target, **updates}]}]})

    verify()
    for updates in (
        dict(path="tests/missing.py"),
        dict(check_label="refund.RefundCases.test_other"),
        dict(check_label="refund.Other.test_limit"),
        dict(assertion_line=3),
        dict(assertion_line=5),
    ):
        with pytest.raises((AssertionError, ValueError)):
            verify(**updates)
