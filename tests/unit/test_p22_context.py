"""Regression cases independent of the field holdout and its score."""

import pytest
from test_p20_contact import MAIN, prepare
from test_p22_handover import arrange, ask
from test_p22_reports import view

from cairn.safety import canonical, sha
from cairn_continuity.handover import concepts
from cairn_continuity.reports import intent


@pytest.mark.parametrize(
    "preamble",
    [
        "debug_flag",
        "Example: find debug_flag",
        "Example:\n  find debug_flag",
        "Trace output: 'find debug_flag'",
        "A literal in the UI is \x60find debug_flag\x60.",
        "The manual says “find debug_flag”.",
        "> find debug_flag",
        "Do not find debug_flag.",
        "Don't look up debug_flag",
        "复现示例：查找 debug_flag",
        "请不要查找 debug_flag",
        "日志：显示 debug_flag 的定义。",
        "例如，debug_flag 在哪里？",
        "\x60\x60\x60\x60text\n~~~\nFind debug_flag\n\x60\x60\x60\nFind debug_flag\n\x60\x60\x60\x60",
    ],
)
def test_positive_request_outranks_examples_notes_and_negations(repo, preamble):
    pins, items = prepare(repo, core=MAIN, noisy="def debug_flag(): pass\n")
    for request in ("Please locate main_code", "请查找 main_code 的定义。"):
        task = preamble + "\n" + request
        assert intent(task).names == ("main_code",)
        assert view(repo, pins, items, task) == ("ABSENT", [])
        task = task.replace("main_code", "invoice_total")
        assert intent(task).names == ("invoice_total",)


@pytest.mark.parametrize(
    "text",
    [
        "Example: find debug_flag. Locate invoice_total",
        "Example: find debug_flag; find \x60invoice_total\x60.",
        "Do not find debug_flag, find 'invoice_total' instead.",
        "请不要查找 debug_flag，请定位 invoice_total。",
        "错误日志：debug_flag 的定义；查询 invoice_total 的定义。",
        "Trace output: find debug_flag. Where is invoice_total defined?",
        "Find invoice_total.\nSample: locate debug_flag.",
        "Find the definition of\ninvoice_total\nExample debug_flag=True",
        "find invoice_total for example",
        "Invoice export fails. For example, debug_flag=True. Find invoice_total.",
    ],
)
def test_request_in_its_own_clause(repo, text):
    pins, items = prepare(
        repo, core="def invoice_total(): pass\n", noisy="def debug_flag(): pass\n"
    )
    assert view(repo, pins, items, text) == ("SYMBOL", ["pkg/core.py"])


@pytest.mark.parametrize(
    "snippet",
    [
        "Example: find debug_flag",
        "Logs: find debug_flag",
        "Do not show me debug_flag",
        "\x60\x60\x60shell\nfind debug_flag\n\x60\x60\x60",
        "示例：请查找 debug_flag",
        ">>> find debug_flag",
        "> show me debug_flag",
        "Trace output: 'find debug_flag'",
    ],
)
def test_snippet_alone_cannot_nominate_and_never_wins_report(repo, snippet):
    pins, items = prepare(repo, core=MAIN, noisy="def debug_flag(): pass\n")
    assert view(repo, pins, items, snippet) == ("ABSENT", [])
    assert view(repo, pins, items, "Invoice export fails.\n" + snippet) == (
        "REPORT",
        ["pkg/core.py"],
    )
    pins = pins.model_copy(update={"manifest": None})
    assert view(repo, pins, items, "Thermal radiation drops after sunrise.\n" + snippet) == (
        "ABSENT",
        [],
    )


def test_still_allow_multiple_names_and_the_narrative_subject(repo):
    pins, items = prepare(
        repo, core="def invoice_total(): pass\n", noisy="def debug_flag(): pass\n"
    )
    assert intent("Find invoice_total and debug_flag").names == ("invoice_total", "debug_flag")
    assert intent("debug_flag\nInvoice export fails.").names == ("debug_flag",)
    assert intent("invoice_total\nExample: find debug_flag").names == ("invoice_total",)
    pins = pins.model_copy(update={"manifest": None})
    assert view(
        repo,
        pins,
        items,
        "The invoice_total method fails on export.\nExample: find debug_flag.",
    ) == ("REPORT", ["pkg/core.py"])


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("Repair JSON parser bug", "Repair CSV parser bug"),
        ("Fix receipt export bug", "Fix image export bug"),
        ("Investigate failed JSON request", "Investigate failed CSV request"),
        ("修复 JSON 请求错误", "修复 CSV 请求错误"),
        ("给发票增加哈希", "给图片增加哈希"),
        ("Investigate missing invoice dateTime", "Investigate missing archive dateTime"),
        ("Example: use ledger reconciliation", "Finish ledger reconciliation"),
    ],
)
def test_workflow_or_one_shared_term_cannot_resume_earlier_project_work(repo, old, new):
    profile, original, items = arrange(repo)
    proof = original.model_copy(update={"topics": concepts(old)})
    profile = profile.model_copy(update={"last": proof.accepted(sha(canonical(proof)))})
    assert ask(repo, profile, proof, items, new)[0] not in {"CONTINUATION", "PREVIOUS"}


@pytest.mark.parametrize(
    "example",
    [
        "For example, find debug_flag",
        "e.g. find debug_flag",
        "Note: e.g. find debug_flag",
        "例如，查找 debug_flag",
        "例如，请查找 debug_flag",
        "## Example\nFind debug_flag",
        "## Examples\n\x60\x60\x60\nfind debug_flag\n\x60\x60\x60",
    ],
)
def test_example_markers_survive_sentence_splitting(example):
    assert not intent(example).names
    assert intent(example + "\n\nFind invoice_total").names == ("invoice_total",)


@pytest.mark.parametrize(
    "text",
    [
        "## Find invoice_total",
        "Please do not search for debug_flag but find invoice_total",
        "Find the definition of:\ninvoice_total\nThe example uses debug_flag",
        "请不要查找 debug_flag 而是查找 invoice_total。",
        "Example: 'find debug_flag'. Find invoice_total.",
    ],
)
def test_split_or_corrected_lookup(text):
    assert intent(text).names == ("invoice_total",)


def test_terms_from_two_sources_still_support_implicit_handover():
    assert len(set(concepts("修复文件哈希及身份")) & set(concepts("identity digest"))) == 2
    assert len(concepts("哈希")) == 1
    assert len(concepts("readFile")) == 1
    assert not concepts("Example: monthly ledger reconciliation")
