"""First-line signals should complement the body without bypassing any existing gate."""

from types import SimpleNamespace

import pytest
from test_p20_contact import MAIN, prepare
from test_p22_reports import view

from cairn.guided.rank import Lead
from cairn_continuity.reports import Intent, _combine, choices


def signal(name, score, kind="title"):
    return Lead(SimpleNamespace(memory_id=name), score, (kind,))


def test_shared_evidence_counts_once_per_ranking():
    a, b, c = signal("a", 8), signal("b", 4), signal("c", 9)
    second = signal("b", 2, "body")
    # The first two ranks agree in reverse order. Prefer the title on equal votes.
    assert _combine([a, b], [second, a]) == [a, second]
    assert _combine([a, b], [second, c]) == [second, a, c]
    # An arbitrary score scale in the two separate searches must not leak across lists.
    assert _combine([a], [signal("c", 5000)])[0] == a
    assert _combine([a, b], []) == [a, b]
    assert _combine([], [a, b]) == [a, b]


@pytest.mark.parametrize(
    "heading",
    [
        "Invoice export fails",
        "Error during invoice export",
        "发票导出失败",
        "## Invoice export fails",
    ],
)
def test_problem_heading_survives_a_precise_incidental_caller(repo, heading):
    pins, records = prepare(
        repo,
        doc=b"",
        ledger="def export_invoice(): pass\n",
        address="def update_shipping_address(): pass\n",
        noise="def debug_flag(): pass\n",
    )
    complaint = heading + "\nThe update_shipping_address action returns invalid amounts."
    expected = ("REPORT", ["pkg/ledger.py", "pkg/address.py"])
    assert view(repo, pins, records, complaint) == expected
    assert view(repo, pins, records, complaint + "\nExample: find debug_flag") == expected
    assert view(repo, pins, records, complaint + "\n请查找 missing_shipping") == ("ABSENT", [])
    assert view(repo, pins, records, complaint + "\nLocate debug_flag") == (
        "SYMBOL",
        ["pkg/noise.py"],
    )


@pytest.mark.parametrize(
    "heading", ["Logs:", "Example:", "示例：", "> find debug_flag", "~~~\nfind debug_flag\n~~~"]
)
def test_no_election_of_a_snippet_as_a_title(repo, heading):
    pins, records = prepare(
        repo, doc=b"", ledger="def export_invoice(): pass\n", noise="def debug_flag(): pass\n"
    )
    task = heading + "\n\nInvoice export fails.\nExample: find debug_flag"
    assert view(repo, pins, records, task) == ("REPORT", ["pkg/ledger.py"])


def test_scripted_entry_has_priority_over_short_name(repo):
    pins, records = prepare(repo, core=MAIN, other="def issue_message(): pass\n")
    task = "Issue message fails.\nObserved invoice export failure.\nExample: debug_flag=True"
    route, paths = view(repo, pins, records, task)
    assert (route, paths[0]) == ("REPORT", "pkg/core.py")


@pytest.mark.parametrize("shape", ["no_support", "tie", "empty", "ambiguous", "one", "long"])
def test_title_cannot_override_ambiguity_or_create_a_result_without_the_body(
    monkeypatch, shape
):
    a = signal("a", 4)
    b = signal("b", 6)
    c = signal("c", 6)
    head = "Title" * 55 if shape == "long" else "Summary"
    text = head if shape == "one" else head + "\nAdditional context"
    calls = []

    def ranking(_root, _records, query, *_, **kw):
        calls.append(query)
        if query == text:
            return {"empty": [], "ambiguous": [b, c]}.get(shape, [a])
        assert kw == {"separate_definitions": True}
        return {"tie": [b, c], "no_support": []}.get(shape, [b])

    monkeypatch.setattr("cairn_continuity.reports.rank", ranking)
    route, ranked = choices(None, [], Intent(report=True, subject=text), ())
    if shape in ("empty", "ambiguous"):
        assert route == ("ABSENT" if shape == "empty" else "AMBIGUOUS")
        assert not ranked
    else:
        assert route == "REPORT" and ranked == [a]
    assert calls == ([text, head] if shape in ("tie", "no_support") else [text])
