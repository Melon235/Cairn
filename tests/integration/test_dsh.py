"""Cairn's real CLI boundary, versioned history, hard rules and Wiki references."""

import json
import os
import subprocess
import sys

import pytest
from conftest import vcs

from cairn.context import TaskScope
from cairn.dsh_history import publish
from cairn.dsh_recall import Recall, recall
from cairn.errors import CairnError
from cairn.safety import canonical

from .support import approve, create, request
from .test_pages import page, record_ref


def cli(service, *args, body=None):
    return subprocess.run(
        [sys.executable, "-I", "-B", "-m", "cairn.cli", *args],
        cwd=service.bound.repo,
        env={
            "HOME": str(service.bound.repo.parent),
            "PATH": os.environ["PATH"],
            "CAIRN_CONFIG": str(service.bound.repo.parent / "cfg"),
            "CAIRN_DSN": os.environ["CAIRN_DSN"],
        },
        input=canonical(body or {}),
        capture_output=True,
        timeout=35,
    )


def test_index_cli_and_recall_across_distinct_processes(service, repo):
    (repo / "src").mkdir()
    (repo / "tests").mkdir()
    (repo / "src/items.py").write_text("class StockItem:\n    def reserve_batch(self): pass\n")
    (repo / "tests/test_items.py").write_text("# Test reservation.\n")
    vcs(repo, "add", "src", "tests")
    vcs(repo, "commit", "-qm", "Prevent duplicate reservation")
    a = cli(service, "dsh-index", "--source-root", "src", "--commits", "5")
    assert a.returncode == 0, a.stderr
    initial = json.loads(a.stdout)
    assert initial["created"] == 1 and len(initial["receipts"]) == 1
    assert initial["head"] == vcs(repo, "rev-parse", "HEAD")
    repeat = publish(service, "src", "tests", 5)
    assert not repeat["receipts"] and repeat["created"] == 0
    assert initial["memory_revision"] == repeat["memory_revision"]
    b = cli(
        service, "dsh-recall", body={"task": "StockItem reserve_batch duplicate reservation"}
    )
    assert b.returncode == 0, b.stderr
    data = json.loads(b.stdout)
    assert data["revision"] == service.store.head() and data["head"] == initial["head"]
    (record,) = data["evidence"]
    assert "StockItem.reserve_batch:2" in record["text"]
    assert "tests/test_items.py" in record["text"]
    assert record["version"] == service.read().view.records[record["id"]].record_version
    (repo / "src/items.py").write_text("def ordinary(): pass\n")
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        publish(service, "src", "tests", 5)
    vcs(repo, "commit", "-qam", "Replace behavior")
    updated = recall(service, Recall(task="StockItem reserve_batch"), repo)
    assert not updated["evidence"] and updated["head"] != initial["head"]


def test_recall_requires_resolved_rules_and_versions(service, repo):
    p = service.capture(
        create(service, scope={"concepts": ["billing"]}, exceptions=["Backfills"])
    )
    body = Recall(
        task="Retry batch", scope=TaskScope(concepts=("billing",), modules=("ingestion",))
    )
    assert not recall(service, body, repo)["rules"]
    mid = approve(service, p)
    with pytest.raises(CairnError, match="MEMORY_NOT_READY"):
        recall(service, Recall(task="Retry batch"), repo)
    rule = service.read().view.records[mid]
    service.capture(request(service, "wiki", wiki_changes=[page(record_ref(rule))]))
    data = recall(service, body, repo)
    assert data["rules"][0]["id"] == mid and data["rules"][0]["exceptions"] == ["Backfills"]
    assert data["wiki"][0]["references"][0]["record_version"] == rule.record_version
    assert data["wiki"][0]["authority"] is False
    assert len(canonical(data)) <= body.max_bytes
    with pytest.raises(CairnError, match="PROJECT_NOT_BOUND"):
        recall(service, body, repo.parent)
    (repo / "design.md").write_text("New contract\n")
    vcs(repo, "commit", "-qam", "replace contract")
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        recall(service, body, repo)


def test_dsh_cli_disallows_secret_and_rule_truncation(service, repo):
    approve(service, service.capture(create(service, body="Keep this condition. " * 60)))
    with pytest.raises(CairnError, match="MANDATORY_CONTEXT_OVERFLOW"):
        recall(service, Recall(task="Retry", max_bytes=512), repo)
    for value in (
        {"task": "password=simulated_value"},
        {"task": "hello", "config": "../elsewhere"},
    ):
        result = cli(service, "dsh-recall", body=value)
        assert result.returncode == 1 and not result.stdout
        assert json.loads(result.stderr)["error_code"] in ("SECRET_DETECTED", "INVALID_REQUEST")
        assert b"simulated_value" not in result.stderr


def test_multiple_intents_share_history_and_reach_untouched_definitions(service, repo):
    src = repo / "pkg"
    src.mkdir()
    (src / "predicates.py").write_text("class In:\n    def id(self): pass\n")
    vcs(repo, "add", "pkg")
    vcs(repo, "commit", "-qm", "Previous definition")
    for i in range(14):
        (src / f"note{i}.py").write_text(f"class Decoy{i}: pass\n")
    (src / "stream.py").write_text("async def stream_invoice(): pass\n")
    (src / "refund.py").write_text("def refund_limit(): pass\n")
    vcs(repo, "add", "pkg")
    vcs(repo, "commit", "-qm", "Check shared invoice ledger")
    oid = vcs(repo, "rev-parse", "HEAD")
    status = publish(service, "pkg", "tests", 1)
    assert status["symbol_only_files"] == 1 and status["created"] == 17
    body = Recall(task="1. invoice stream_invoice\n2. Check In expressions；3. refund_limit")
    out = recall(service, body, repo)
    assert len(canonical(out)) <= body.max_bytes
    a, b, c = out["evidence"][:3]
    assert "stream_invoice:1" in a["text"] and a["intents"] == [1]
    assert "In:1" in b["text"] and b["intents"] == [2]
    assert "refund_limit:1" in c["text"] and 3 in c["intents"]
    assert sum(e["text"].count(oid[:12]) for e in out["evidence"]) == 1
    assert len(out["evidence"]) == 3
    other = recall(service, Recall(task="invoice", intents=("`id`",)), repo)
    assert [item["text"] for item in other["evidence"]] == ["In.id:2"]
    assert "In:1" in recall(service, Recall(task="status__in"), repo)["evidence"][0]["text"]
    assert not recall(service, Recall(task="In this file"), repo)["evidence"]
    assert (
        len(canonical(recall(service, body.model_copy(update={"max_bytes": 620}), repo))) <= 620
    )


def test_review_historical_fault_then_capture_and_read_from_a_fresh_cli(service, repo):
    from .dsh_support import refund

    review = refund(repo)
    previous = service.store.head()
    discovery = cli(service, "dsh-faults", "--source-root", "pkg", "--commits", "2")
    assert discovery.returncode == 0, discovery.stderr
    (candidate,) = json.loads(discovery.stdout)["candidates"]
    assert candidate["fields"] == {"trigger": review.trigger, "symptom": review.symptom}
    assert candidate["commit"] == review.commit and "cause" in candidate["missing"]
    assert candidate["status"] == "REVIEW_REQUIRED"
    selection = cli(service, "dsh-lesson", "-", body=review)
    assert selection.returncode == 0, selection.stderr
    request = json.loads(selection.stdout)
    assert not request["test_evidence"]
    assert service.store.head() == previous
    first = cli(service, "capture", "-", body=request)
    assert first.returncode == 0, first.stderr
    repeat = cli(service, "capture", "-", body=request)
    receipt = json.loads(first.stdout)
    assert receipt["receipt_id"] == json.loads(repeat.stdout)["receipt_id"]
    assert receipt["receipt_id"] == service.change_get(request["idempotency_key"]).receipt_id
    result = cli(service, "dsh-recall", body={"task": "refund limit"})
    (lesson,) = json.loads(result.stdout)["evidence"]
    assert lesson["id"] == receipt["accepted_ids"][0] and lesson["kind"] == "LESSON"
    assert lesson["conditions"] == [review.trigger] and lesson["exceptions"] == list(
        review.exceptions
    )
    assert review.commit in lesson["text"] and review.principle in lesson["text"]
    (locator,) = lesson["tests"]
    assert locator["action"] == "VERIFY" and locator["assertion_line"] == 5
    assert locator["path"] == review.test_path and locator["symbol"] == review.test_symbol
    diagnosis = lesson["diagnosis"]
    assert diagnosis["cause"] == review.cause and diagnosis["symptom"] == review.symptom
    check, gap = diagnosis["verification"]["checks"]
    assert check["expected"] == review.expected and gap["gap"] == review.gaps[0].gap


def test_fault_review_rejects_unrelated_or_changed_definitions_and_dirty_tree(service, repo):
    from cairn.dsh_faults import prepare

    from .dsh_support import refund

    review = refund(repo)
    for wrong in ({"code_symbol": "unchanged"}, {"test_symbol": "test_other"}):
        with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
            prepare(service, review.model_copy(update=wrong))
    path = repo / review.code_path
    path.write_text(path.read_text() + "\n# same definition\n")
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        prepare(service, review)
    vcs(repo, "commit", "-qam", "Unrelated edit")
    assert prepare(service, review).code_snapshot.head_commit != review.commit
    path.write_text(path.read_text().replace("min(", "max("))
    vcs(repo, "commit", "-qam", "Drift from the original fix")
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        prepare(service, review)


def test_no_automatic_lesson_from_sensitive_title_or_constant_assertion(service, repo):
    from cairn.dsh_faults import discover, prepare

    from .dsh_support import refund

    review = refund(repo, "assert True")
    with pytest.raises(CairnError, match="SOURCE_UNVERIFIED"):
        prepare(service, review)
    vcs(repo, "commit", "--amend", "-qm", "Fix password=simulated_value")
    out = discover(repo, vcs(repo, "rev-parse", "HEAD"), "pkg", "tests", 2)
    assert not out["candidates"] and out["skipped"] == 1


def test_host_minimum_is_not_a_memory_hit_or_prior_pass(service, repo):
    from cairn.safety import sha

    from .dsh_support import refund

    review = refund(repo)
    path = repo / review.test_path
    target = {
        "key": "must",
        "test": dict(
            runner="pytest",
            path=review.test_path,
            symbol=review.test_symbol,
            content_sha256=sha(path.read_bytes()),
        ),
        "expected_cases": ["b" * 64],
    }
    body = {"task": "unrelated", "minimum": [target]}
    initial = cli(service, "dsh-recall", body=body)
    assert initial.returncode == 0, initial.stderr
    data = json.loads(initial.stdout)
    assert not data["evidence"]
    (check,) = data["minimum"]
    assert check["action"] == "RUN" and check["status"] == "NOT_RUN"
    assert check["expected_count"] == 1
    path.write_text(path.read_text() + "# drift\n")
    assert recall(service, Recall(**body), repo)["minimum"][0]["action"] == "REVIEW_SOURCE"
    for args in [
        {**body, "minimum": [target] * 2},
        {**body, "minimum": [{**target, "command": "untrusted"}]},
    ]:
        assert cli(service, "dsh-recall", body=args).returncode == 1


def test_join_rule_wiki_lesson_and_one_hop_in_real_projection(service, repo):
    from .dsh_support import workspace

    rule, fact, target = workspace(service, repo)
    body = Recall(task="Refund limit in ledger", minimum=(target,))
    output = recall(service, body, repo)
    print("combined bytes", len(canonical(output)))
    assert len(canonical(output)) <= body.max_bytes
    assert output["rules"][0]["version"] == rule.record_version
    assert output["minimum"][0]["status"] == "NOT_RUN"
    assert [r["kind"] for r in output["evidence"]] == ["LESSON", "IMPLEMENTATION_FACT"]
    assert output["evidence"][1]["version"] == fact.record_version
    (section,) = output["wiki"]
    assert section["section_id"] == "refund" and not section["authority"]
    assert section["references"][0]["record_version"] == rule.record_version
    assert output["links"] == [
        dict(type="implemented_by", source_ids=["src"], **{"from": "R1", "to": "E2"})
    ]
    assert not output["partial"]
    assert output["evidence"][0]["cause"]["current"] and output["entries"][0]["line"] == 1
    assert output["evidence"][0]["add_regression"] == ["gap1"]
    tight = recall(service, body.model_copy(update={"max_bytes": 1080}), repo)
    assert tight["partial"] and tight["rules"] == output["rules"]
    assert tight["minimum"] == output["minimum"] and not tight.get("links")
    assert len(canonical(tight)) <= 1080
    # The hard rule can lead to a related fact even for an unrelated query.
    linked = recall(service, Recall(task="xyzzy"), repo)
    assert linked["links"][0]["to"] == "E1"
    assert linked["evidence"][0]["id"] == fact.memory_id
    source = repo / "pkg/billing.py"
    source.write_text("# new line before definition\n" + source.read_text())
    live = recall(service, body, repo)
    assert live["entries"][0]["line"] == 2
    assert "CHANGED_CAUSE" in live["entries"][0]["reasons"]
    assert not live["evidence"][0]["cause"]["current"]


def test_wiki_dependency_without_lexical_match_and_explicit_offline_fallback(service, repo):
    from .support import draft
    from .test_pages import op_ref

    note = draft(
        service, kind="IMPLEMENTATION_FACT", title="Opaque", body="Independent reference"
    )
    service.capture(
        request(
            service,
            "guide",
            operations=[dict(op="create", record=note)],
            wiki_changes=[page(op_ref(), body="Orange marmalade")],
        )
    )
    req = Recall(task="marmalade", scope=TaskScope(modules=("ingestion",)))
    out = recall(service, req, repo, atlas_local=True)
    assert out["degraded"] == ["INDEX_UNAVAILABLE"] and out["ranking"] == "LOCAL_BM25"
    (section,) = out["wiki"]
    assert section["references"][0]["memory_id"] == out["evidence"][0]["id"]
    limited = recall(service, req.model_copy(update={"max_bytes": 650}), repo)
    assert limited["partial"] and not limited["wiki"] and not limited["evidence"]


def test_version_locked_detail_pages_and_reject_stale_handles(service, repo):
    from cairn.dsh_detail import DetailRequest, read_detail

    from .dsh_support import LONG_SECTION, workspace

    _, _, target = workspace(service, repo, details=True)
    initial = recall(
        service, Recall(task="Refund limit in ledger", details=True, minimum=[target]), repo
    )
    assert initial["partial"] and len(canonical(initial)) <= 3800
    (offer,) = initial["more"]
    assert offer["section_id"] == "limits" and b"SYNTHETIC_DETAIL" not in canonical(initial)
    query = DetailRequest(
        id=offer["id"],
        version=offer["version"],
        section_id=offer["section_id"],
        revision=initial["revision"],
        snapshot=initial["snapshot"],
    )
    from cairn.safety import sha

    item = dict(
        ref="D1",
        version=offer["version"],
        section=sha((offer["version"] + "\0" + offer["section_id"]).encode()),
    )
    lookup = dict(head=initial["head"], revision=initial["revision"], items=[item])
    identity = cli(service, "dsh-identify", body=lookup)
    assert identity.returncode == 0 and b"SYNTHETIC_DETAIL" not in identity.stdout
    assert json.loads(identity.stdout)["items"][0]["section_id"] == "limits"
    for update in (
        {"items": [item, item]},
        {"items": [{**item, "section": "0" * 64}]},
        {"revision": "0" * 40},
        {"head": "f" * 40},
    ):
        invalid = cli(service, "dsh-identify", body={**lookup, **update})
        assert invalid.returncode == 1 and not invalid.stdout
    chunks = []
    request = query
    while True:
        output = read_detail(service, request, repo)
        assert len(canonical(output)) <= 2048 and output["authority"] is False
        assert output["offset"] == sum(map(len, chunks))
        chunks.append(output["text"])
        if output["next"] is None:
            break
        request = query.model_copy(update={"offset": output["next"]})
    assert len(chunks) > 2 and "".join(chunks) == LONG_SECTION
    for bad, reason in [
        ({"id": "nonexistent"}, "NOT_FOUND"),
        ({"offset": len(LONG_SECTION)}, "INVALID_REQUEST"),
        ({"version": "b" * 64}, "REVISION_CONFLICT"),
        ({"revision": "0" * 40}, "REVISION_CONFLICT"),
        ({"snapshot": "f" * 64}, "VERSION_UNRESOLVED"),
    ]:
        with pytest.raises(CairnError, match=reason):
            read_detail(service, query.model_copy(update=bad), repo)
    history = initial["evidence"][1]
    answer = cli(
        service,
        "dsh-read",
        body=query.model_copy(
            update={
                "id": history["id"],
                "version": history["version"],
                "section_id": None,
            }
        ),
    )
    assert answer.returncode == 0 and "refund:1" in json.loads(answer.stdout)["text"]
    (repo / "unrelated.md").write_text("changed\n")
    old = cli(
        service,
        "dsh-identify",
        body={**lookup, "items": [{"ref": "E2", "version": history["version"]}]},
    )
    assert old.returncode == 0
    (title,) = json.loads(old.stdout)["items"]
    assert title["status"] == "SNAPSHOT_ONLY" and title["title"] == history["title"]
    assert "text" not in title and "body" not in title
    assert not any(
        item["version"] == history["version"]
        for item in recall(service, Recall(task="refund"), repo)["evidence"]
    )
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        read_detail(service, query, repo)


def test_exact_paths_and_host_scope_do_not_admit_unrelated_history_or_rules(service, repo):
    from cairn.dsh_detail import DetailRequest, read_detail
    from cairn.dsh_history import HISTORY_TAG

    for name in ("a", "b"):
        directory = repo / "pkg" / name
        directory.mkdir(parents=True)
        (directory / "ledger.py").write_text(f"class Entry{name}: pass\n")
    vcs(repo, "add", "pkg")
    vcs(repo, "commit", "-qm", "Prior navigation")
    publish(service, "pkg", "tests", 1)
    result = recall(service, Recall(task="pkg/b/ledger.py", details=True), repo)
    lead = result["evidence"][0]
    assert lead["title"] == "pkg/b/ledger.py" and "Entryb:1" in lead["text"]
    assert not recall(service, Recall(task="pkg/missing.py"), repo)["evidence"]
    assert not recall(service, Recall(task="pkg/missing/ledger.py"), repo)["evidence"]
    restricted = TaskScope(paths=("pkg/a/ledger.py",))
    limited = recall(service, Recall(task="ledger.py", scope=restricted), repo)
    assert [x["title"] for x in limited["evidence"]] == ["pkg/a/ledger.py"]
    query = DetailRequest(
        id=lead["id"],
        version=lead["version"],
        revision=result["revision"],
        snapshot=result["snapshot"],
        scope=restricted,
    )
    with pytest.raises(CairnError, match="NOT_FOUND"):
        read_detail(service, query, repo)
    rule = service.capture(create(service, scope={"concepts": [HISTORY_TAG]}))
    approve(service, rule)
    other = Recall(task="ledger.py", scope=TaskScope(concepts=("other",)))
    assert not recall(service, other, repo)["rules"]
    with pytest.raises(CairnError, match="MEMORY_NOT_READY"):
        recall(service, Recall(task="ledger.py"), repo)


def test_review_class_method_with_unittest_and_exact_dotted_label(service, repo):
    from cairn.dsh_faults import prepare

    from .dsh_support import refund

    original = refund(repo)
    (repo / "tests/__init__.py").write_text("")
    (repo / original.code_path).write_text(
        "def refund(amount, limit):\n    return max(0, min(amount, limit))\n"
    )
    (repo / original.test_path).write_text(
        "import unittest\nfrom pkg.billing import refund\n\n"
        "class BillingTests(unittest.TestCase):\n"
        "    def test_zero(self):\n        self.assertEqual(refund(3, -1), 0)\n"
    )
    vcs(repo, "add", "pkg", "tests")
    vcs(repo, "commit", "-qm", "Fix below-zero balance")
    review = original.model_copy(
        update={
            "commit": vcs(repo, "rev-parse", "HEAD"),
            "test_symbol": "BillingTests.test_zero",
            "runner": "unittest",
            "trigger": "Negative balance",
            "symptom": "Negative refund",
            "cause": "Missing lower bound",
            "exercise": "Request three with a balance of minus one",
            "expected": "Refund zero",
            "principle": "Do not refund negative amounts",
            "gaps": (),
        }
    )
    patch = prepare(service, review)
    assert not patch.test_evidence
    service.capture(patch)
    (lesson,) = recall(service, Recall(task="Negative balance"), repo)["evidence"]
    (check,) = lesson["tests"]
    assert check["symbol"] == review.test_symbol and check["runner"] == review.runner
    assert check["action"] == "VERIFY" and check["assertion_line"] == 6
    label = lesson["diagnosis"]["regression"]
    assert label == "tests.test_billing.BillingTests.test_zero"
    # Only this synthetic fixture is executed. Discovery/prepare/recall never run project code.
    actual = subprocess.run(
        [sys.executable, "-B", "-m", "unittest", label],
        cwd=repo,
        env={"PATH": os.environ["PATH"]},
        capture_output=True,
        timeout=10,
    )
    assert actual.returncode == 0 and b"Ran 1 test" in actual.stderr


def test_host_auto_and_strict_retrieval_are_explicit_and_do_not_invoke_llm(
    service, repo, monkeypatch
):
    from cairn import atlas
    from cairn.rerank import Gateway

    for key in atlas.VARIABLES:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(Gateway, "for_request", lambda *_: pytest.fail("unexpected LLM"))
    req = Recall(task="billing")
    args = ("dsh-recall", "--host-json")
    result = json.loads(cli(service, *args, body={"task": "billing"}).stdout)
    assert result["format"] == 2
    assert result["retrieval"]["requested"] == "lexical"
    assert result["retrieval"]["reasons"] == []
    assert result["memory"]["ranking"] == "LOCAL_BM25"
    legacy = cli(service, *args, "--retrieval", "auto", body={"task": "billing"})
    auto_result = json.loads(legacy.stdout)
    assert auto_result["retrieval"]["requested"] == "auto"
    assert auto_result["retrieval"]["reasons"] == ["ATLAS_NOT_CONFIGURED"]
    assert auto_result["memory"]["ranking"] == "LOCAL_BM25"
    for mode in ("atlas-required", "vector"):
        strict = cli(service, *args, "--retrieval", mode, body={"task": "billing"})
        assert strict.returncode and not strict.stdout
        assert json.loads(strict.stderr)["error_code"] == "INDEX_UNAVAILABLE"
    monkeypatch.setenv(atlas.VARIABLES[0], "synthetic")
    local_default = recall(service, req, repo, host_json=True)
    assert local_default["retrieval"] == result["retrieval"]
    auto = recall(service, req, repo, retrieval="auto", host_json=True)
    assert auto["retrieval"]["reasons"] == ["ATLAS_CONFIG_INCOMPLETE"]
    for key in atlas.VARIABLES:
        monkeypatch.setenv(key, "synthetic")
    unavailable = recall(service, req, repo, retrieval="auto", host_json=True)
    assert unavailable["retrieval"]["reasons"] == ["INDEX_UNAVAILABLE"]
    for mode in ("atlas-required", "vector"):
        with pytest.raises(CairnError, match="INDEX_UNAVAILABLE"):
            recall(service, req, repo, retrieval=mode)
    local = recall(service, req, repo, retrieval="lexical", host_json=True)
    assert not local["retrieval"]["reasons"] and local["retrieval"]["ordering"] == "NONE"


def test_implicit_history_guide_is_eligible_only_with_its_exact_current_sources(service, repo):
    from cairn.context import matches_record
    from cairn.dsh_detail import DetailRequest, read_detail
    from cairn.dsh_faults import prepare
    from cairn.dsh_history import HISTORY_TAG

    from .dsh_support import refund

    review = refund(repo)
    receipt = service.capture(prepare(service, review))
    lesson = service.read().view.records[receipt.accepted_ids[0]]
    assert matches_record(lesson, TaskScope(), HISTORY_TAG)
    for changes in ({"paths": ("other.py",)}, {"paths": ()}, {"modules": ("restricted",)}):
        other = lesson.model_copy(update={"scope": lesson.scope.model_copy(update=changes)})
        assert not matches_record(other, TaskScope(), HISTORY_TAG)
    guide = page(
        dict(
            memory_id=lesson.memory_id,
            record_version=lesson.record_version,
            source_ids=[s.source_id for s in lesson.sources],
        ),
        page_id="history",
    )
    guide.update(
        scope=lesson.scope,
        kind="lesson",
        sections=[
            dict(section_id="limits", title="Balances", body="Refund above available funds.")
        ],
    )
    unrelated = {**guide, "page_id": "hidden", "scope": {"modules": ["other"]}}
    service.capture(request(service, "guides", wiki_changes=[guide, unrelated]))
    out = recall(service, Recall(task="Refund funds", details=True), repo)
    (section,) = out["wiki"]
    assert section["page_id"] == "history" and not section["authority"]
    assert section["references"][0]["memory_id"] == out["evidence"][0]["id"]
    req = DetailRequest(
        id="history",
        section_id="limits",
        version=section["page_version"],
        revision=out["revision"],
        snapshot=out["snapshot"],
    )
    assert read_detail(service, req, repo)["text"] == section["body"]
    for scope in (TaskScope(paths=("pkg/other.py",)), TaskScope(concepts=("elsewhere",))):
        denied = recall(service, Recall(task="Refund funds", scope=scope), repo)
        assert not denied["wiki"] and not denied["evidence"]
        with pytest.raises(CairnError, match="SCOPE_DENIED"):
            read_detail(service, req.model_copy(update={"scope": scope}), repo)


def test_current_python_structure_and_exact_names_defeat_workflow_distractions(service, repo):
    from cairn.dsh_syntax import syntax

    (repo / "ocean").mkdir()
    files = {
        "tools": "def stop(): pass\ndef ocean(): pass\n",
        "session": "def credential(): pass\n",
        "leases": "async def pump(stream):\n    async for x in stream:\n        yield x\n",
        "stale": "def unrelated(): pass\n# async for never executes\n",
        "timing": "def s(): pass\n",
    }
    for name, code in files.items():
        (repo / f"ocean/{name}.py").write_text(code)
    vcs(repo, "add", "ocean")
    vcs(repo, "commit", "-qm", "Initial package")
    publish(service, "ocean", "tests", 1)
    task = "Ocean's async generators can stop early."
    noisy = task + "\n\nWork independently in one session. Do not commit or use the network."
    replies = [recall(service, Recall(task=v), repo) for v in (task, noisy)]
    assert replies[0] == replies[1]
    first = replies[0]["evidence"][0]
    assert first["title"] == "ocean/leases.py" and "pump:1" in first["text"]
    assert not {"ocean/session.py", "ocean/timing.py", "ocean/stale.py"} & {
        t["title"] for t in replies[0]["evidence"]
    }
    target = recall(service, Recall(task="Expose ocean.timing.clock()"), repo)
    assert target["evidence"][0]["title"] == "ocean/timing.py"
    assert not recall(service, Recall(task="unseen_zqv"), repo)["evidence"]
    old = list(service.read().view.records.values())
    assert syntax(repo, old, (frozenset({"async", "generator"}),))
    (repo / "ocean/leases.py").write_text(files["leases"] + "# drift\n")
    assert not syntax(repo, old, (frozenset({"async", "generator"}),))


def test_model_projection_is_bounded_and_carries_complete_rule_and_recoverable_check(
    service, repo
):
    from .dsh_support import workspace

    _, _, target = workspace(service, repo, details=True)
    request = Recall(task="Refund limit", details=True, minimum=(target,), check_root="tests")
    result = recall(service, request, repo, host_json=True)
    visible, full = result["display"], result["memory"]
    assert len(canonical(visible)) < len(canonical(full))
    assert len(canonical(visible)) <= request.max_bytes
    assert visible["rules"] == full["rules"] and visible["minimum"] == full["minimum"]
    assert visible["entries"] == full["entries"] and visible["links"] == full["links"]
    assert visible["wiki"][0]["references"] == [{"ref": "R1", "source_ids": ["src"]}]
    assert visible["wiki"][0]["body"] == full["wiki"][0]["body"]
    assert visible["rules"][0]["exceptions"] == ["Manual reversal"]
    assert visible["evidence"][0]["conditions"] == full["evidence"][0]["conditions"]
    assert visible["evidence"][0]["exceptions"] == full["evidence"][0]["exceptions"]
    assert visible["evidence"][0]["add_regression"] == ["gap1"]
    assert visible["more"][0]["section_id"] == "limits"
    assert "id" not in visible["more"][0] and "version" in full["more"][0]
    with pytest.raises(CairnError, match="MANDATORY_CONTEXT_OVERFLOW"):
        recall(service, request.model_copy(update={"max_bytes": 512}), repo, host_json=True)
