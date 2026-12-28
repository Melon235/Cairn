"""A declaration in the narrative and a request for one must remain distinguishable."""

import pytest
from test_p20_contact import MAIN, prepare
from test_p22_reports import view

from cairn_continuity.reports import intent

REPORT = "Invoice export fails for documents awaiting approval."


@pytest.mark.parametrize(
    "observation",
    [
        "When exporting, I find missing_value unexpectedly high.",
        "I find \x60missing_value\x60 in the output.",
        "I find the function missing_value hard to debug.",
        "WE FIND missing_value unreliable.",
        "We also find missing_value is wrong after reopening.",
        "I often find missing_value in empty rows.",
        "I still find missing_value to be inconsistent.",
        "During triage we sometimes find missing_value twice.",
        "We find\nmissing_value still present.",
        "I find missing_value and other_flag both wrong.",
        "I find missing_value is wrong. Where does the exporter lose data?",
        "我找到 missing_value 后，发现导出的数字不正确。",
        "我们查找 missing_value 时会出现重复记录。",
        "我在查找 missing_value 时遇到导出错误。",
        "我尝试定位 missing_value 时程序直接返回。",
        "我们正在定位 missing_value 引起的导出错误。",
    ],
)
def test_narrated_observations_are_still_searchable(observation):
    data = intent(REPORT + "\n" + observation)
    assert data.report and not data.names
    assert "missing_value" in data.subject


@pytest.mark.parametrize(
    "question",
    [
        "Find missing_value",
        "I need you to find missing_value.",
        "Where can I find missing_value?",
        "How could we find missing_value?",
        "Where do I usually find missing_value",
        "Can we find missing_value?",
        "Where might I find \x60missing_value\x60?",
        "Why can't I find missing_value?",
        "I can't find missing_value.",
        "Can I find\nmissing_value here?",
        "Please find missing_value.",
        "Find the definition of missing_value.",
        "We need to find missing_value immediately.",
        "请帮我找到 missing_value",
        "能替我查找 missing_value 吗？",
        "帮我定位 missing_value。",
        "我能在哪里找到 missing_value？",
        "如何查找 missing_value？",
        "我想查找 missing_value。",
        "请查找\nmissing_value",
        "请告诉我 missing_value 在哪里。",
        "请为我查找 missing_value",
    ],
)
def test_real_requests_retain_priority(question):
    assert intent(REPORT + "\n" + question).names == ("missing_value",)


@pytest.mark.parametrize(
    "observation", ["I find missing_value still empty.", "我们查找 missing_value 时导出错误。"]
)
def test_explicit_question_after_an_observation_controls_the_lookup(repo, observation):
    pins, items = prepare(repo, core=MAIN, billing="def quote_amount(): pass\n")
    text = REPORT + "\n" + observation
    assert view(repo, pins, items, text) == ("REPORT", ["pkg/core.py"])
    assert view(repo, pins, items, text + "\nFind quote_amount") == (
        "SYMBOL",
        ["pkg/billing.py"],
    )
    assert view(repo, pins, items, text + "\n请定位 unknown_symbol") == ("ABSENT", [])


@pytest.mark.parametrize("prefix", ["I find", "We find", "我们查找"])
def test_an_ambiguous_short_input_alone_keeps_the_previous_exact_lookup(prefix):
    assert intent(f"{prefix} missing_value").names == ("missing_value",)


@pytest.mark.parametrize(
    "ending", ["I find missing_value hard to read.", "I find\nmissing_value hard to read."]
)
def test_real_absence_is_never_rescued_by_narrative_or_example(repo, ending):
    pins, items = prepare(repo, core=MAIN, other="def missing_value(): pass\n")
    task = REPORT + "\n" + ending + "\nExample: find missing_value"
    assert view(repo, pins, items, task + "\nWhere can I find unavailable_name?") == (
        "ABSENT",
        [],
    )


@pytest.mark.parametrize("status", ["verified", "failed", "ambiguous"])
@pytest.mark.parametrize(
    "observation", ["I find stale_flag is still set.", "我在查找 stale_flag 时遇到了错误。"]
)
def test_descriptive_report_cannot_implicitly_resume_a_different_prior(
    repo, status, observation
):
    from test_p22_handover import arrange, ask

    data = arrange(
        repo,
        "pkg/main.py" if status == "verified" else None,
        "FAILED" if status == "failed" else "ACCEPTED",
    )
    query = "Cache refresh fails after reloading a stale cache.\n" + observation
    route, files = ask(repo, *data, query)
    assert route == "REPORT" and files[0] == "pkg/cache.py"
    assert ask(repo, *data, query + "\nWhere can I find missing_hook?") == ("ABSENT", [])
    assert ask(repo, *data, query + "\n请查找 apply_discount") == ("SYMBOL", ["pkg/main.py"])
