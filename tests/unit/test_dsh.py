import pytest
from conftest import vcs
from pydantic import ValidationError

from cairn.dsh_history import HISTORY_TAG, collect
from cairn.dsh_recall import Recall, terms
from cairn.errors import CairnError
from cairn.safety import sha


def example(repo):
    (repo / "pkg").mkdir()
    (repo / "tests").mkdir()
    source = repo / "pkg/ledger.py"
    source.write_text(
        'raise RuntimeError("never execute")\n'
        "class Invoice:\n"
        '    async def issueReceipt(self, format="not imported"): ...\n'
    )
    (repo / "tests/test_ledger.py").write_text("# New regression\n")
    vcs(repo, "add", "pkg", "tests")
    vcs(repo, "commit", "-qm", "Use an invoice receipt")
    return source, vcs(repo, "rev-parse", "HEAD")


def test_history_reads_only_pinned_ancestors_and_locations(repo):
    source, start = example(repo)
    blob = source.read_bytes()
    source.write_text("class FutureAnswer: pass\n")
    vcs(repo, "commit", "-qam", "future patch")
    result = collect(repo, "shop", start, "pkg", "tests", 1)
    assert result.commits == (start,)
    (fact,) = result.drafts
    assert fact.title == "pkg/ledger.py" and fact.sources[0].content_sha256 == sha(blob)
    assert fact.sources[0].code_commit == start and fact.scope.concepts == (HISTORY_TAG,)
    assert "Invoice.issueReceipt:3" in fact.body
    assert start + " Use an invoice receipt | tests touched: tests/test_ledger.py" in fact.body
    assert all(
        x not in fact.body
        for x in ("FutureAnswer", "future patch", "not imported", "never execute")
    )


def test_history_handles_empty_commits_and_never_ingests_sensitive_subjects(repo):
    source, first = example(repo)
    source.write_text("def invoice(): pass\n")
    vcs(repo, "commit", "-qam", "password=simulated_value")
    vcs(repo, "commit", "--allow-empty", "--allow-empty-message", "-qm", "")
    top = vcs(repo, "rev-parse", "HEAD")
    result = collect(repo, "shop", top, "pkg", "tests", 3)
    assert len(result.commits) == 3 and result.commits[-1] == first
    assert result.skipped == 1 and "simulated_value" not in result.drafts[0].body


def test_history_skips_symlinks_and_rejects_overlapping_or_unsafe_paths(repo):
    _, head = example(repo)
    (repo / "pkg/not_source.py").symlink_to("../design.md")
    (repo / "pkg/[outside].py").write_text("class InvalidPath: pass")
    vcs(repo, "add", "pkg")
    vcs(repo, "commit", "-qm", "New link")
    latest = collect(repo, "shop", vcs(repo, "rev-parse", "HEAD"), "pkg", "tests", 2)
    assert [d.title for d in latest.drafts] == ["pkg/ledger.py"]
    for root, tests, depth in (
        ("pkg", "pkg/tests", 2),
        ("../outside", "tests", 2),
        ("pkg", "tests", 0),
    ):
        with pytest.raises(ValueError if root.startswith("..") else CairnError):
            collect(repo, "shop", head, root, tests, depth)


def test_recall_tokenization_and_request_limits():
    assert set(terms("Invoice.issueReceipt and get_batch_id")) >= {
        "issue",
        "receipt",
        "issuereceipt",
        "invoice",
        "get_batch_id",
        "batch",
    }
    for extra in (
        {"max_bytes": True},
        {"max_bytes": 511},
        {"max_bytes": 8193},
        {"project": "other"},
    ):
        with pytest.raises(ValidationError):
            Recall(task="look up invoices", **extra)


def test_symbols_outlive_short_history_window_without_attaching_an_unrelated_commit(repo):
    source, _ = example(repo)
    source.write_text("class In:\n    def id(self): pass\n")
    vcs(repo, "commit", "-qam", "Prior implementation")
    vcs(repo, "commit", "--allow-empty", "-qm", "No matching change")
    head = vcs(repo, "rev-parse", "HEAD")
    result = collect(repo, "shop", head, "pkg", "tests", 1)
    assert result.symbols_only == 1
    (item,) = result.drafts
    assert item.body == "In:1\nIn.id:2"
    assert item.sources[0].content_sha256 == sha(source.read_bytes())
    assert item.sources[0].code_commit == head


def test_short_symbols_not_plain_prepositions_and_bounded_query_groups():
    from cairn.dsh_search import intents

    assert set(terms("In expressions `id` Q ip.x")) >= {"in", "id", "q", "x"}
    assert "in" not in terms("In this file look in the catalog")
    assert "in" in terms("__in") and "in" in terms("status__in")
    assert "退款" in terms("支持退款路径")
    assert set(terms("pkg/opaque.py")) == {"opaque", "opaque.py", "pkg/opaque.py"}
    assert "py" not in terms("opaque.py")
    assert "id" in terms("Invoice.id")
    assert intents("1. receipts\n2. receipts；3. 延期支付") == (
        {"receipts"},
        {"延期", "期支", "支付"},
    )
    assert intents("ignored", ("one", "two")) == ({"one"}, {"two"})
    groups = intents(";".join(f"step{i}" for i in range(9)))
    assert len(groups) == 6 and groups[-1] == {"step5", "step6", "step7", "step8"}
    with pytest.raises(ValidationError):
        Recall(task="look", intents=["entry"] * 7)


def test_commit_dedup_is_version_exact_and_excerpts_are_bounded():
    from cairn.dsh_search import display

    first, second = "a" * 40, "a" * 39 + "b"
    note = f"Invoice:1\n{first} prior change\n{second} distinct"
    assert display(note, {first}) == ("Invoice:1\n" + "a" * 12 + " distinct", {second})
    assert display("账" * 141, set()) == ("", set())


def test_only_build_timeout_scales_with_local_flush_barriers():
    from cairn.atlas import _timeout

    assert _timeout({"action": "retrieve", "manifest": range(648)}) == 180
    assert _timeout({"action": "build", "manifest": range(5)}) == 900
    assert _timeout({"action": "build", "reuse": range(648)}) == 900
    assert _timeout({"action": "build", "manifest": range(648)}) > 648 * 30
    assert _timeout({"action": "build", "manifest": range(100000)}) == 43200


def test_strict_hybrid_checks_actual_dense_current_and_bge_signal():
    from dataclasses import replace

    from cairn.dsh_recall import _retrieval
    from cairn.dsh_search import LocalHistory
    from cairn.evidence import Evidence

    ranker = LocalHistory()
    hit = dict(
        dense_hits=8,
        bm25_hits=4,
        ordering="RERANKER",
        scores={"rerank_score": 0.86, "dense_score": 0.0},
    )
    ok = Evidence("v", (), "STRUCTURED+HYBRID", (hit, hit))
    ranker.semantic = ok
    status = _retrieval("atlas-required", ranker, "v", [])
    assert status["parents"] == status["scored"] == 2
    assert status["parent_channels"] == [dict(dense=True, bm25=False, reranked=True)] * 2
    assert status["dense_hits"] == 8 and status["bm25_hits"] == 4
    for degraded in (
        Evidence(),
        replace(ok, indexed_revision="old"),
        replace(ok, documents=({**hit, "ordering": "RRF"},)),
        replace(ok, documents=({**hit, "scores": {}},)),
        replace(ok, documents=({**hit, "dense_hits": 0},)),
    ):
        ranker.semantic = degraded
        with pytest.raises(CairnError, match="INDEX_UNAVAILABLE"):
            _retrieval("atlas-required", ranker, "v", [])
    ranker.semantic = ok
    with pytest.raises(CairnError, match="INDEX_UNAVAILABLE"):
        _retrieval("atlas-required", ranker, "v", ["INDEX_LAG"])


def test_search_focus_preserves_problem_and_technical_terms_without_delivery_noise():
    from cairn.dsh_search import _queries, focus

    issue = "Fix Ocean's session expiry.\n\nHandle commands that legitimately contain spaces."
    task = (
        issue
        + "\n\nWork independently in one session. Do not edit Git metadata."
        + "\n\nReport the tests. Use the following command to run tests.\ncheck junk"
    )
    assert focus(task) == issue
    assert focus(task, ("typed", "question")) == "typed\nquestion"
    assert "s" not in terms(issue) and "s" in terms("use `s`")
    assert focus("记录超时\n\n禁止联网。执行命令并汇报结果。") == "记录超时"
    known = {"ocean/a.py", "ocean/b.py", "ocean/c.py"}
    assert _queries("Ocean", (), known) == ()
    assert "ocean/b.py" in _queries("ocean.b.expire()", (), known)[0]
    assert not _queries("In this file", (), known)


def test_global_semantic_rank_does_not_override_a_different_intents_best_match():
    from cairn.dsh_search import _blend

    ranks = [[n] for n in (9, 8, 7, 6, 5, 4, 3, 2, 1)]
    assert _blend(ranks, {8: 1})[0] == 0
    assert _blend(ranks, {1: 1})[0] == 1
    assert _blend([[0], [0]], {1: 1}) == []


def test_projection_dedupe_requires_exact_same_visible_example_and_source():
    from cairn.dsh_display import Budget

    check = dict(
        check_id="sample", failure_mode="dup", exercise="提交两次", expected="只写一次"
    )
    rule = dict(id="R", version="v2")
    lesson = dict(
        id="L",
        version="v1",
        kind="LESSON",
        title="Unique",
        sources=["handler.py"],
        diagnosis=dict(
            symptom="dup",
            cause="double write",
            regression="custom",
            verification=dict(checks=[check], invariants=["只写一次", "不改变余额"]),
        ),
    )
    page = dict(
        title="Writes",
        section_id="e",
        section_title="重复",
        body="提交两次 → 只写一次",
        authority=False,
        references=[dict(memory_id="L", record_version="v1", source_ids=["a"])],
    )
    raw = dict(evidence=[lesson], rules=[rule], wiki=[page])
    budget = Budget(3800, True)

    def plan():
        return budget.view(raw)["evidence"][0]["diagnosis"]["verification"]

    assert plan()["checks"] == [dict(check_id="sample", exercise_and_expected="W1")]
    assert plan()["invariants"] == ["不改变余额"]
    page["references"][0].update(memory_id="R", record_version="v2")
    assert plan()["checks"][0]["expected"] == "只写一次"
    page["references"][0].update(memory_id="L", record_version="v1")
    page["body"] += "!"
    assert plan()["checks"][0]["exercise"] == check["exercise"]
    raw["wiki"].clear()
    assert "expected" in plan()["checks"][0] and check["failure_mode"] == "dup"


def test_rooted_check_labels_use_exact_paths_and_never_hint_stale_sources():
    from cairn.dsh_display import Budget

    budget = Budget(3800, True, "spec")
    test = dict(
        runner="unittest",
        path="spec/ledger/charges.py",
        symbol="ChargeTests.test_refund",
        action="VERIFY",
    )
    invalid = [
        {**test, **bad}
        for bad in (
            {"action": "REVIEW_SOURCE"},
            {"path": "spec_x/test.py"},
            {"path": "spec/__init__.py"},
            {"symbol": "bad arg"},
            {"path": "spec/a-b/tests.py"},
            {"runner": "pytest"},
        )
    ]
    budget.labels([test, *invalid])
    assert test["check_label"] == "ledger.charges.ChargeTests.test_refund"
    assert not any("check_label" in row for row in invalid)


def test_async_syntax_support_requires_the_requested_operation_not_just_an_async_function():
    import ast

    from cairn.dsh_syntax import votes

    def matched(source):
        node = ast.parse(source).body[0]
        queries = ("async iteration", "async generator", "async context manager", "async await")
        return [bool(w) for w in votes(node, tuple(frozenset(q.split()) for q in queries))]

    assert matched(
        "async def process(iterator, generator, manager):\n"
        "    with manager:\n        for item in iterator:\n            await generator(item)\n"
    ) == [False, False, False, True]
    assert (
        matched("async def outer():\n    async def inner():\n        yield 1\n") == [False] * 4
    )
    assert matched("async def outer():\n    return lambda: (yield 1)\n") == [False] * 4
    assert matched("async def pump(s):\n    async for item in s:\n        yield item\n") == [
        True,
        True,
        False,
        False,
    ]
    assert matched("async def pump(s):\n    return [x async for x in s]\n") == [
        True,
        False,
        False,
        False,
    ]
    assert matched("async def lease(m):\n    async with m:\n        await m()\n") == [
        False,
        False,
        True,
        True,
    ]
    assert (
        matched("def sync(iterator):\n    for x in iterator:\n        yield x\n") == [False] * 4
    )


def test_vector_requires_a_current_dense_result_without_sparse_or_rerank_channels():
    from dataclasses import replace

    from cairn.dsh_recall import _retrieval
    from cairn.dsh_search import LocalHistory
    from cairn.evidence import Evidence

    ranker = LocalHistory()
    hit = dict(dense_hits=8, bm25_hits=0, ordering="DENSE", scores={"dense_score": 0.0})
    ok = Evidence("v", (), "STRUCTURED+DENSE", (hit,))
    ranker.semantic = ok
    status = _retrieval("vector", ranker, "v", [])
    assert status["current"] and status["ordering"] == "DENSE" and not status["scored"]
    with pytest.raises(CairnError, match="INDEX_UNAVAILABLE"):
        _retrieval("atlas-required", ranker, "v", [])
    for degraded in (
        Evidence(),
        replace(ok, indexed_revision="old"),
        replace(ok, mode="STRUCTURED+HYBRID"),
        replace(ok, documents=({**hit, "ordering": "RRF"},)),
        replace(ok, documents=({**hit, "scores": {}},)),
        replace(ok, documents=({**hit, "scores": {"dense_score": 0.7, "rerank_score": 0.8}},)),
        replace(ok, documents=({**hit, "dense_hits": 0},)),
        replace(ok, documents=({**hit, "bm25_hits": 5},)),
    ):
        ranker.semantic = degraded
        with pytest.raises(CairnError, match="INDEX_UNAVAILABLE"):
            _retrieval("vector", ranker, "v", [])


def test_dense_worker_route_is_bound_to_the_request_and_parent_scores():
    from cairn.evidence import AtlasEvidence, Retrieved, _check_route

    assert not AtlasEvidence(None, vector_only=True).allow_llm
    parent = dict(
        document_id="doc",
        revision_id="rev",
        context_id="section",
        content="text",
        retrieval_chunk_ids=["child"],
        scores={"dense_score": 0.5},
    )
    response = dict(
        evidence=[parent],
        mode="DENSE_ONLY",
        ordering="DENSE",
        dense_hits=1,
        bm25_hits=0,
        runtime_fingerprint="e" * 64,
    )
    dense = Retrieved.model_validate(response)
    _check_route(dense, True)
    with pytest.raises(CairnError):
        _check_route(dense, False)
    for change in (
        {"mode": "HYBRID"},
        {"ordering": "RRF"},
        {"dense_hits": 0},
        {"bm25_hits": 3},
        {"degraded": True},
        {"runtime_fingerprint": None},
        {
            "retrieval_timings": dict(
                reused_worker=True,
                embedding_load_ms=0,
                search_ms=0,
                ranking_ms=0,
                parents_ms=0,
                worker_ms=1,
                total_ms=2,
                reranker_reused=True,
            )
        },
        *(
            {"evidence": [{**parent, "scores": fields}]}
            for fields in [
                {},
                {"dense_score": None},
                {"dense_score": 0.5, "fusion_score": 1},
                {"dense_score": 0.5, "bm25_score": 0},
                {"dense_score": 0.5, "rerank_score": 0},
            ]
        ),
    ):
        with pytest.raises(CairnError, match="INDEX_UNAVAILABLE"):
            _check_route(Retrieved.model_validate({**response, **change}), True)
