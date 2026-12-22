"""Remove only rule echoes, before Atlas retrieval or optional paid ranking."""

import pytest

from cairn.context import QueryService
from cairn.evidence import sync
from cairn.safety import canonical

from .support import create, request
from .test_pages import accepted_rule, page, record_ref
from .test_wiki_evidence import GET, QUERY
from .test_wiki_evidence import wire as wire


def test_exact_rule_echo_never_enters_search_or_consumes_budget(service, wire):
    rule = accepted_rule(service)
    change = page(record_ref(rule), body=rule.body)
    service.capture(request(service, "guide", wiki_changes=[change]))
    assert sync(service)["documents"] == 3
    before = service.wiki_get(GET)
    assert before["index_status"] == "READY"
    assert before["page"]["sections"] == change["sections"]
    q = QueryService(service)
    pack = q.context(QUERY)
    supplied = wire.history[-1]
    assert set(supplied["documents"]) == set(supplied["manifest"])
    assert len(supplied["documents"]) == 2
    assert [s["section_id"] for s in pack.wiki_context] == ["attempt"]
    assert len(pack.supporting_documents) == 2
    assert sum(rule.body in p["content"] for p in pack.supporting_documents) == 1
    assert pack.mandatory_constraints[0]["record_version"] == rule.record_version
    assert pack.coverage.complete and pack.coverage.wiki_deduplicated == 1
    assert not pack.coverage.wiki_omitted and not pack.coverage.omitted
    assert pack.budget.used == len(canonical(pack))
    assert service.wiki_get(GET) == before
    small = q.context(QUERY.model_copy(update={"token_budget": 100}))
    assert small.error_code == "MANDATORY_CONTEXT_OVERFLOW"
    assert small.budget.used == len(canonical(small))
    assert not small.supporting_documents and not small.wiki_context


@pytest.mark.parametrize("case", ["extra", "multi", "different_record"])
def test_related_but_distinct_section_survives(service, wire, case):
    rule = accepted_rule(service)
    lesson = service.capture(
        create(service, "other", kind="LESSON", body=rule.body, conditions=["Timeout"])
    )
    other = service.read().view.records[lesson.accepted_ids[0]]
    refs = {
        "extra": [record_ref(rule)],
        "multi": [record_ref(rule), record_ref(other)],
        "different_record": [record_ref(other)],
    }
    value = rule.body + (" Even if retrying twice." if case == "extra" else "")
    service.capture(request(service, "guide", wiki_changes=[page(*refs[case], body=value)]))
    sync(service)
    pack = QueryService(service).context(QUERY)
    assert not pack.coverage.wiki_deduplicated
    assert "wiki_deduplicated" not in pack.coverage.model_dump()
    assert set(w["section_id"] for w in pack.wiki_context) == {"identity", "attempt"}
    assert len(wire.history[-1]["documents"]) == 4
    assert pack.lessons[0]["conditions"] == ["Timeout"]
