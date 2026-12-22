"""Synthetic pair of sources for the dsh engineering checks."""

from conftest import vcs

from cairn.dsh_faults import FaultReview


def refund(repo, assertion="assert refund(9, 4) == 4", *, labels=False):
    (repo / "pkg").mkdir()
    (repo / "tests").mkdir()
    (repo / "pkg/__init__.py").write_text("")
    code = repo / "pkg/billing.py"
    test = repo / "tests/test_billing.py"
    tail = "\n\ndef unchanged():\n    return 42\n" + "# synthetic context data\n" * 500
    code.write_text("def refund(amount, limit):\n    return amount\n" + tail)
    test.write_text("from pkg.billing import refund\n")
    if labels:
        (repo / "tests/test_labels.py").write_text(
            "import unittest\nfrom pkg.billing import refund\n"
            "class LabelTests(unittest.TestCase):\n"
            "    def test_limit(self):\n        self.assertEqual(refund(9,4),4)\n"
        )
    vcs(repo, "add", "pkg", "tests")
    vcs(repo, "commit", "-qm", "Initial ledger")
    code.write_text("def refund(amount, limit):\n    return min(amount, limit)\n" + tail)
    test.write_text(
        "from pkg.billing import refund\n\n\ndef test_refund():\n    " + assertion + "\n"
    )
    vcs(
        repo,
        "commit",
        "-qam",
        "Fix refund overflow\n\nCairn-Trigger: Request above limit\n"
        "Cairn-Symptom: Excess refund\nCairn-Cause: ambiguous\nCairn-Cause: duplicate",
    )
    return FaultReview(
        commit=vcs(repo, "rev-parse", "HEAD"),
        code_path="pkg/billing.py",
        code_symbol="refund",
        test_path="tests/test_billing.py",
        test_symbol="test_refund",
        trigger="Request above limit",
        symptom="Excess refund",
        cause="Limit was ignored",
        principle="Clamp to the smaller amount",
        exercise="Request nine with four available",
        expected="Refund four",
        exceptions=("Manual reversal",),
        gaps=[
            dict(
                failure_mode="Zero credit",
                exercise="Request one with zero available",
                expected="Refund zero",
                gap="Missing zero-balance case",
            )
        ],
    )


LONG_SECTION = "SYNTHETIC_DETAIL " + '分段 "退款"\n' * 500


def workspace(service, repo, *, details=False):
    from cairn.dsh_faults import prepare
    from cairn.dsh_history import publish

    from .support import approve, create, request
    from .test_pages import page, record_ref

    review = refund(repo, labels=details)
    publish(service, "pkg", "tests", 2)
    (fact,) = [r for r in service.read().view.records.values() if r.title == review.code_path]
    lesson = service.capture(prepare(service, review))
    rule_id = approve(
        service,
        service.capture(
            create(
                service,
                key="cap",
                title="Refund policy",
                body="Never exceed available credit.",
                exceptions=["Manual reversal"],
                relations=[
                    dict(type="implemented_by", target_id=fact.memory_id, source_ids=["src"])
                ],
            )
        ),
    )
    rule = service.read().view.records[rule_id]
    guide = page(record_ref(rule), page_id="ledger")
    guide.update(
        title="Ledger",
        scope={},
        sections=[
            dict(
                section_id="refund",
                title="Refund workflow",
                body="Check the available amount before refund.",
            ),
            dict(section_id="echo", title="Refund policy", body=rule.body),
        ],
    )
    if details:
        guide["sections"].append(
            dict(
                section_id="limits",
                title="Ledger refund limits",
                body=LONG_SECTION,
            )
        )
    service.capture(request(service, "guide", wiki_changes=[guide]))
    target = dict(
        key="must",
        test=dict(
            runner="pytest",
            path=review.test_path,
            symbol=review.test_symbol,
            content_sha256=service.read()
            .view.records[lesson.accepted_ids[0]]
            .sources[1]
            .content_sha256,
        ),
    )
    return rule, fact, target
