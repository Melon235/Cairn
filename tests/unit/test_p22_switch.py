"""A subject-change marker is not file evidence, a permission, or a reason to resume."""

import pytest
from test_p20_contact import prepare
from test_p22_handover import arrange, ask
from test_p22_reports import view

from cairn_continuity.handover import concepts

HEADERS = (
    "New topic:",
    "new task -",
    "Different task:",
    "Unrelated:",
    "Change of subject:",
    "## New topic\n",
    "Please switch to ",
    "Switch to:",
    "New subject — ",
    "新话题：",
    "换个任务，",
    "请切换到",
    "改做",
    "与之前无关：",
    "换个话题：",
)


@pytest.mark.parametrize("prefix", HEADERS)
def test_leading_boundary_is_not_source_evidence(repo, prefix):
    pins, items = prepare(
        repo,
        doc=b"",
        writer="def writer(new, subject, switch, topic, change, task, different, unrelated, please): return new\n",
        cli="def submit_order(): pass\n",
    )
    assert view(repo, pins, items, prefix + " quartz marmot.") == ("ABSENT", [])
    assert view(repo, pins, items, prefix + " Find submit_order.") == ("SYMBOL", ["pkg/cli.py"])
    assert view(repo, pins, items, prefix + " Find missing_symbol.")[0] == "ABSENT"
    assert (
        view(repo, pins, items, prefix + " submit_order\nExample: find missing_symbol")[0]
        == "SYMBOL"
    )


@pytest.mark.parametrize("prefix", HEADERS)
def test_a_switch_is_not_implicit_continuation(repo, prefix):
    data = arrange(repo)
    assert ask(repo, *data, prefix + " monthly ledger reconciliation.") == ("ABSENT", [])
    assert ask(repo, *data, prefix + " Continue where we left off.") == ("ABSENT", [])
    assert ask(repo, *data, prefix + " Find refresh_cache.") == ("SYMBOL", ["pkg/cache.py"])
    assert ask(repo, *data, "Continue where we left off.") == ("PREVIOUS", ["pkg/main.py"])
    assert concepts(prefix + " Ledger reconciliation") == concepts("Ledger reconciliation")


@pytest.mark.parametrize(
    "prompt",
    ["New topic", "New topic:", "Different task.", "请换个话题", "新任务：", "switch to"],
)
def test_marker_alone_abstains(repo, prompt):
    pins, items = prepare(
        repo, doc=b"", writer="def writer(new, topic, switch, task): return new\n"
    )
    assert view(repo, pins, items, prompt) == ("ABSENT", [])


@pytest.mark.parametrize(
    "subject",
    [
        "Find new_topic",
        "The new_topic function is broken.",
        "Find switch_to",
        "请查找 switch_to",
        "Find the definition of new_topic",
    ],
)
def test_actual_name_is_preserved(repo, subject):
    pins, items = prepare(
        repo, doc=b"", writer="def new_topic(): pass\ndef switch_to(): pass\n"
    )
    assert view(repo, pins, items, subject)[1] == ["pkg/writer.py"]


def test_missing_definition_and_quoted_command_do_not_override_a_real_question(repo):
    pins, items = prepare(
        repo, doc=b"", writer="def new_topic(): pass\n", jobs="def named_worker(): pass\n"
    )
    task = "New topic: job creation fails.\nExample: find new_topic\n请查找 named_worker。"
    assert view(repo, pins, items, task) == ("SYMBOL", ["pkg/jobs.py"])
    assert view(repo, pins, items, task.replace("named_worker", "missing_worker")) == (
        "ABSENT",
        [],
    )
    assert view(repo, pins, items, "New topic: read pkg/jobs.py") == ("DIRECT", ["pkg/jobs.py"])


@pytest.mark.parametrize(
    "query",
    [
        "New topic creation fails",
        "A different task: find named_worker",
        "New topic.item",
        "new_task",
        "Find switch_to",
        "switch toBinary",
        "New topic/child",
        "They said ‘change of subject:’.",
        "Example: New task: reset",
        "> Switch to billing",
        "New subject matter",
        "日志：换个任务，复现如下",
    ],
)
def test_no_switch_inside_names_prose_or_quotations(query):
    from cairn_continuity.reports import change_subject

    assert change_subject(query) is None


def test_new_namespace_does_not_silently_upgrade_old_topic_receipts(repo):
    from cairn.safety import canonical, sha

    profile, proof, items = arrange(repo)
    old = proof.model_copy(
        update={
            "topics": tuple(
                sha(b"continuity-2\0" + t) for t in (b"ledger", b"monthly", b"reconciliation")
            )
        }
    )
    profile = profile.model_copy(update={"last": old.accepted(sha(canonical(old)))})
    assert (
        ask(repo, profile, old, items, "Finish the monthly ledger reconciliation.")[0]
        == "ABSENT"
    )
    # Explicit continuation is based on the signed delivery, not the old topic words.
    assert ask(repo, profile, old, items, "继续上次的工作") == ("PREVIOUS", ["pkg/main.py"])


def test_changing_topic_does_not_loosen_the_receipt_requirement(repo):
    from cairn.errors import CairnError

    profile, proof, items = arrange(repo)
    changed = proof.model_copy(update={"primary": "pkg/cache.py"})
    with pytest.raises(CairnError):
        ask(repo, profile, changed, items, "New topic: Find refresh_cache")


def test_no_extraneous_filename_when_target_path_is_missing(repo):
    pins, items = prepare(repo, doc=b"", writer="def new_topic(): pass\n")
    assert view(repo, pins, items, "New topic: read pkg/missing.py") == view(
        repo, pins, items, "read pkg/missing.py"
    )
